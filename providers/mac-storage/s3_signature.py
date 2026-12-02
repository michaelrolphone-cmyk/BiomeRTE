"""Verify the original request target with botocore's S3 V4 signing primitives."""

import datetime as dt
import hmac
import re
from urllib.parse import parse_qsl

from botocore.auth import S3SigV4Auth
from botocore.awsrequest import AWSRequest, HTTPHeaders
from botocore.credentials import Credentials


class S3Error(Exception):
    def __init__(self, code, status=400, message=None):
        self.code, self.status, self.message = code, status, message or code
        super().__init__(self.message)


def verify(method, target, headers, identity, now=None):
    deny = S3Error("SignatureDoesNotMatch", 403)
    now = now or dt.datetime.now(dt.timezone.utc)
    raw_query = target.partition("?")[2]
    fields = parse_qsl(raw_query, keep_blank_values=True)
    query = dict(fields)
    if any(
        sum(k == name for k, _ in fields) > 1 for name in query if name.lower().startswith("x-amz-")
    ):
        raise deny
    presigned = "X-Amz-Algorithm" in query
    algorithm = "AWS4-HMAC-SHA256"
    try:
        if presigned:
            if "authorization" in headers or query["X-Amz-Algorithm"] != algorithm:
                raise deny
            credential, signed, actual, stamp = (
                query["X-Amz-" + k] for k in ("Credential", "SignedHeaders", "Signature", "Date")
            )
            expires = int(query["X-Amz-Expires"])
            if not 1 <= expires <= 604800:
                raise deny
            pieces = [p for p in raw_query.split("&") if p.partition("=")[0] != "X-Amz-Signature"]
            canonical_target = target.partition("?")[0] + "?" + "&".join(pieces)
            payload_hash = headers.get("x-amz-content-sha256", "UNSIGNED-PAYLOAD")
        else:
            auth = headers.get("authorization", "")
            if not auth.startswith(algorithm + " "):
                raise S3Error("AccessDenied", 403)
            attrs = dict(part.strip().split("=", 1) for part in auth[len(algorithm) :].split(","))
            credential, signed, actual = (
                attrs[k] for k in ("Credential", "SignedHeaders", "Signature")
            )
            stamp = headers["x-amz-date"]
            expires = 900
            canonical_target = target
            payload_hash = headers["x-amz-content-sha256"]
        access, day, region, service, suffix = credential.split("/")
        at = dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
        age = (now - at).total_seconds()
        if age < -900 or age > expires:
            raise S3Error("AccessDenied" if presigned else "RequestTimeTooSkewed", 403)
        if (
            access != identity[0]
            or day != stamp[:8]
            or region != "us-east-1"
            or service != "s3"
            or suffix != "aws4_request"
            or not re.fullmatch("[a-f0-9]{64}", actual)
        ):
            raise deny
        names = signed.split(";")
        if (
            names != sorted(set(names))
            or "host" not in names
            or not presigned
            and "x-amz-date" not in names
        ):
            raise deny
        # No unsigned operation-changing x-amz header may accompany a valid signature.
        if any(
            k.startswith("x-amz-")
            and k not in names
            and k not in ("x-amz-content-sha256", "x-amz-user-agent")
            for k in headers
        ):
            raise deny
        sign_headers = HTTPHeaders()
        for k in names:
            if not re.fullmatch(r"[a-z0-9-]+", k):
                raise deny
            sign_headers[k] = headers[k]
        request = AWSRequest(method=method, url="https://" + headers["host"] + canonical_target)
        request.context["timestamp"] = stamp
        signer = S3SigV4Auth(Credentials(*identity), service, region)
        canonical = "\n".join(
            (
                method,
                canonical_target.partition("?")[0],
                signer.canonical_query_string(request),
                signer.canonical_headers(sign_headers) + "\n",
                signed,
                payload_hash,
            )
        )
        expected = signer.signature(signer.string_to_sign(request, canonical), request)
        if not hmac.compare_digest(expected, actual):
            raise deny
        return payload_hash
    except (KeyError, ValueError, UnicodeError):
        raise deny from None
