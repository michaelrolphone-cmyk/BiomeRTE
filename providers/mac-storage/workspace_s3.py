"""Path-style S3 on the mounted Biome workspace. Served by Gunicorn gthread."""

import base64
from contextlib import ExitStack
from datetime import datetime, timezone
from email.utils import formatdate
import errno
from http import HTTPStatus
import json
import re
import sqlite3
import time
from urllib.parse import parse_qsl, quote, unquote
import uuid
from xml.etree import ElementTree as ET

import volumes
import s3_objects as obj
from s3_payload import Payload
from s3_signature import S3Error, verify
from workspace_db import WorkspaceError, namespace
from workspace_s3_config import credentials

XMLNS = "http://s3.amazonaws.com/doc/2006-03-01/"
SYSTEM_HEADERS = {
    "content-type",
    "content-disposition",
    "content-encoding",
    "cache-control",
    "content-language",
    "expires",
}
ERRORS = {
    "WORKSPACE_OFFLINE": ("ServiceUnavailable", 503),
    "WRONG_NAMESPACE": ("ServiceUnavailable", 503),
    "NAMESPACE_NOT_FOUND": ("NoSuchBucket", 404),
    "INVALID_NAMESPACE": ("InvalidBucketName", 400),
    "NAMESPACE_NOT_EMPTY": ("BucketNotEmpty", 409),
}


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def fields(root, **values):
    for k, v in values.items():
        ET.SubElement(root, k).text = str(v)
    return root


def xml(root, status=200):
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return status, {"Content-Type": "application/xml", "Content-Length": str(len(data))}, [data]


def doc(tag, **values):
    return fields(ET.Element(tag, xmlns=XMLNS), **values)


def empty(status=200, **headers):
    return status, {"Content-Length": "0", **headers}, []


def parse(body, tag):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise S3Error("MalformedXML") from None
    for el in root.iter():
        el.tag = el.tag.rsplit("}", 1)[-1]
    if root.tag != tag:
        raise S3Error("MalformedXML")
    return root


def number(value, low, high, error="InvalidArgument"):
    try:
        n = int(value)
        if low <= n <= high:
            return n
    except (ValueError, TypeError):
        pass
    raise S3Error(error)


def list_buckets(q):
    if set(q) - {"max-buckets", "continuation-token", "prefix", "bucket-region"}:
        raise S3Error("InvalidRequest")
    if q.get("bucket-region", "us-east-1") != "us-east-1":
        raise S3Error("InvalidArgument")
    limit = number(q.get("max-buckets", 10000), 1, 10000) if q else None
    after = ""
    if "continuation-token" in q:
        try:
            after = base64.b64decode(
                q["continuation-token"], altchars=b"-_", validate=True
            ).decode("ascii")
            obj.bucket_name(after)
        except (ValueError, UnicodeError, S3Error):
            raise S3Error("InvalidToken") from None
    root = doc("ListAllMyBucketsResult")
    fields(ET.SubElement(root, "Owner"), ID="biome", DisplayName="Biome")
    buckets = ET.SubElement(root, "Buckets")
    if "prefix" in q:
        fields(root, Prefix=q["prefix"])
    last = ""
    for path in sorted(
        (volumes.MOUNT / "namespaces").glob("*.sqlite"), key=lambda p: p.stem
    ):
        name = path.stem
        if (
            name <= after
            or not name.startswith(q.get("prefix", ""))
            or path.is_symlink()
            or not path.is_file()
        ):
            continue
        try:
            obj.bucket_name(name)
        except S3Error:
            continue
        if limit is not None and len(buckets) == limit:
            fields(
                root,
                ContinuationToken=base64.urlsafe_b64encode(last.encode("ascii")).decode(
                    "ascii"
                ),
            )
            break
        stat = path.stat()
        entry = fields(
            ET.SubElement(buckets, "Bucket"),
            Name=name,
            CreationDate=iso(getattr(stat, "st_birthtime", stat.st_mtime)),
        )
        if q:
            fields(entry, BucketRegion="us-east-1")
        last = name
    return xml(root)


def metadata(h):
    out = {k: v for k, v in h.items() if k in SYSTEM_HEADERS or k.startswith("x-amz-meta-")}
    enc = ",".join(
        t.strip()
        for t in out.get("content-encoding", "").split(",")
        if t.strip() and t.strip().lower() != "aws-chunked"
    )
    out.pop("content-encoding", None)
    if enc:
        out["content-encoding"] = enc
    return out


def matches(value, etag):
    return value is not None and (
        "*" in value.split(",") or '"' + etag + '"' in [s.strip() for s in value.split(",")]
    )


def precondition(db, key, h, stamp):
    if "if-none-match" not in h and "if-match" not in h:
        return
    try:
        etag = obj.info(db, obj.locate(db, key), stamp)[0]
    except S3Error as exc:
        if exc.code != "NoSuchKey":
            raise
        if "if-match" in h:
            raise S3Error("PreconditionFailed", 412)
        return
    if (
        matches(h.get("if-none-match"), etag)
        or "if-match" in h
        and not matches(h["if-match"], etag)
    ):
        raise S3Error("PreconditionFailed", 412)


def list_keys(db, bucket, q, stamp):
    v2 = q.get("list-type") == "2"
    if "list-type" in q and not v2:
        raise S3Error("InvalidArgument")
    prefix, delimiter = q.get("prefix", ""), q.get("delimiter", "")
    maximum = number(q.get("max-keys", 1000), 0, 1000)
    after = q.get("start-after", "") if v2 else q.get("marker", "")
    if "continuation-token" in q:
        try:
            after = base64.b64decode(
                q["continuation-token"], altchars=b"-_", validate=True
            ).decode()
        except (ValueError, UnicodeError):
            raise S3Error("InvalidToken")
    encoding = q.get("encoding-type")
    if encoding not in (None, "url"):
        raise S3Error("InvalidArgument")
    show = lambda value: quote(value, safe="/") if encoding else value
    root = doc("ListBucketResult", Name=bucket, Prefix=show(prefix), MaxKeys=maximum)
    if delimiter:
        fields(root, Delimiter=show(delimiter))
    if encoding:
        fields(root, EncodingType=encoding)
    if not v2:
        fields(root, Marker=show(after))
    if "continuation-token" in q:
        fields(root, ContinuationToken=q["continuation-token"])
    if "start-after" in q:
        fields(root, StartAfter=show(q["start-after"]))
    seen = 0
    truncated = False
    last = after
    if maximum:
        rows = db.execute(
            "SELECT path,id FROM ("
            + obj.KEYS
            + ") WHERE substr(path,1,length(?))=? AND path>? ORDER BY path",
            (prefix, prefix, after),
        )
        for key, node in rows:
            idx = key.find(delimiter, len(prefix)) if delimiter else -1
            label = key if idx < 0 else key[: idx + len(delimiter)]
            if label <= last:
                continue
            if seen == maximum:
                truncated = True
                break
            if idx >= 0:
                fields(ET.SubElement(root, "CommonPrefixes"), Prefix=show(label))
            else:
                etag, modified, size, _ = obj.info(db, node, stamp)
                fields(
                    ET.SubElement(root, "Contents"),
                    Key=show(key),
                    LastModified=iso(modified),
                    ETag='"' + etag + '"',
                    Size=size,
                    StorageClass="STANDARD",
                )
            seen += 1
            last = label
    fields(root, IsTruncated=str(truncated).lower())
    if v2:
        fields(root, KeyCount=seen)
    if truncated:
        if v2:
            fields(root, NextContinuationToken=base64.urlsafe_b64encode(last.encode()).decode())
        else:
            fields(root, NextMarker=show(last))
    return xml(root)


def read_object(db, key, method, h, stamp):
    node = obj.locate(db, key)
    etag, modified, size, meta = obj.info(db, node, stamp)
    out = {
        **meta,
        "ETag": '"' + etag + '"',
        "Last-Modified": formatdate(modified, usegmt=True),
        "Accept-Ranges": "bytes",
    }
    if "if-match" in h and not matches(h["if-match"], etag):
        raise S3Error("PreconditionFailed", 412)
    if matches(h.get("if-none-match"), etag):
        return empty(304, ETag=out["ETag"])
    start, end, status = 0, size, 200
    if "range" in h:
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", h["range"])
        if not match or not any(match.groups()) or not size:
            raise S3Error("InvalidRange", 416)
        a, b = match.groups()
        if a:
            start = int(a)
            end = min(size, int(b) + 1) if b else size
        else:
            start = max(0, size - int(b))
        if start >= end:
            raise S3Error("InvalidRange", 416)
        status = 206
        out["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
    out["Content-Length"] = str(end - start)
    out.setdefault("content-type", "application/octet-stream")
    return status, out, [] if method == "HEAD" else obj.read_blocks(db, node, start, end)


def copy(db, bucket, key, h, stamp, stack):
    source = h["x-amz-copy-source"].lstrip("/")
    sb, sep, sk = unquote(source).partition("/")
    if not sep or "?" in source:
        raise S3Error("InvalidArgument")
    obj.bucket_name(sb)
    source_db = db if sb == bucket else stack.enter_context(namespace(sb))
    if source_db is not db:
        obj.initialize(source_db)
        source_db.execute("BEGIN")
    old = obj.locate(source_db, sk)
    etag, _, _, meta = obj.info(source_db, old, stamp)
    if "x-amz-copy-source-if-match" in h and not matches(h["x-amz-copy-source-if-match"], etag):
        raise S3Error("PreconditionFailed", 412)
    new = obj.hide(db)
    etag, _ = obj.put_blocks(db, new, obj.read_blocks(source_db, old))
    directive = h.get("x-amz-metadata-directive", "COPY")
    if directive not in ("COPY", "REPLACE"):
        raise S3Error("InvalidRequest")
    obj.publish(db, key, new, etag, meta if directive == "COPY" else metadata(h))
    return xml(doc("CopyObjectResult", ETag='"' + etag + '"', LastModified=iso(time.time())))


def multipart(db, bucket, key, q, h, body, method):
    if "uploads" in q and key and method == "POST":
        body.small()
        uid = uuid.uuid4().hex
        db.execute(
            "INSERT INTO s3_uploads VALUES(?,?,?,?)",
            (uid, key, json.dumps(metadata(h)), int(time.time())),
        )
        return xml(doc("InitiateMultipartUploadResult", Bucket=bucket, Key=key, UploadId=uid))
    uid = q["uploadId"]
    obj.upload(db, key, uid)
    if method == "PUT" and "partNumber" in q:
        no = number(q["partNumber"], 1, 10000)
        if "x-amz-copy-source" in h:
            raise S3Error("NotImplemented", 501)
        old = db.execute(
            "SELECT node FROM s3_parts WHERE upload=? AND number=?", (uid, no)
        ).fetchone()
        node = obj.hide(db)
        etag, size = obj.put_blocks(db, node, body.chunks())
        if old:
            obj.discard(db, old[0])
        db.execute("INSERT INTO s3_parts VALUES(?,?,?,?,?)", (uid, no, node, etag, size))
        return empty(ETag='"' + etag + '"')
    if method == "GET":
        marker = number(q.get("part-number-marker", 0), 0, 10000)
        limit = number(q.get("max-parts", 1000), 1, 1000)
        rows = db.execute(
            "SELECT number,etag,size FROM s3_parts WHERE upload=? AND number>? ORDER BY number LIMIT ?",
            (uid, marker, limit + 1),
        ).fetchall()
        root = doc(
            "ListPartsResult",
            Bucket=bucket,
            Key=key,
            UploadId=uid,
            PartNumberMarker=marker,
            MaxParts=limit,
            IsTruncated=str(len(rows) > limit).lower(),
        )
        for no, etag, size in rows[:limit]:
            fields(ET.SubElement(root, "Part"), PartNumber=no, ETag='"' + etag + '"', Size=size)
        if len(rows) > limit:
            fields(root, NextPartNumberMarker=rows[limit - 1][0])
        return xml(root)
    if method == "DELETE":
        body.small()
        obj.abort(db, uid)
        return empty(204)
    if method == "POST":
        parts = parse(body.small(), "CompleteMultipartUpload").findall("Part")
        requested = [
            (
                number(p.findtext("PartNumber"), 1, 10000, "InvalidPart"),
                (p.findtext("ETag") or "").strip('"'),
            )
            for p in parts
        ]
        etag = obj.complete(db, key, uid, requested)
        return xml(
            doc("CompleteMultipartUploadResult", Bucket=bucket, Key=key, ETag='"' + etag + '"')
        )
    raise S3Error("NotImplemented", 501)


def dispatch(method, route, q, h, body, stack, mount):
    if not volumes.mounted():
        raise S3Error("ServiceUnavailable", 503, "Workspace is offline")
    unsupported = (
        "x-amz-server-side-encryption",
        "x-amz-copy-source-server-side-encryption",
        "x-amz-object-lock-",
        "x-amz-grant-",
        "x-amz-tagging",
        "x-amz-website-redirect-location",
    )
    if (
        any(name.startswith(unsupported) for name in h)
        or h.get("x-amz-storage-class", "STANDARD") != "STANDARD"
        or h.get("x-amz-acl", "private") != "private"
    ):
        raise S3Error("NotImplemented", 501, "Unsupported S3 storage or access policy")
    if h.get("x-amz-expected-bucket-owner", "biome") != "biome":
        raise S3Error("AccessDenied", 403)
    bucket, _, key = route.partition("/")
    if not bucket:
        if method != "GET" or key:
            raise S3Error("InvalidRequest")
        return list_buckets(q)
    obj.bucket_name(bucket)
    # Explicit operation-specific query sets prevent an unsupported subresource
    # (e.g. DELETE ?tagging) from becoming a different, destructive request.
    listing = {
        "list-type",
        "prefix",
        "delimiter",
        "marker",
        "start-after",
        "encoding-type",
        "max-keys",
        "continuation-token",
        "fetch-owner",
    }
    normal = set()
    if not key and method == "GET":
        normal = (
            listing
            if not ("location" in q or "uploads" in q)
            else (
                {"location"}
                if "location" in q
                else {"uploads", "prefix", "key-marker", "upload-id-marker", "max-uploads"}
            )
        )
    elif not key and method == "POST":
        normal = {"delete"}
    elif key and ("uploadId" in q or "uploads" in q):
        normal = {
            "GET": {"uploadId", "part-number-marker", "max-parts"},
            "PUT": {"uploadId", "partNumber"},
            "POST": {"uploadId"} if "uploadId" in q else {"uploads"},
            "DELETE": {"uploadId"},
        }.get(method, set())
    if set(q) - normal:
        raise S3Error("NotImplemented", 501)
    if not key and method == "PUT":
        data = body.small()
        if data and parse(data, "CreateBucketConfiguration").findtext("LocationConstraint") not in (
            "us-east-1",
            None,
        ):
            raise S3Error("InvalidLocationConstraint")
        with namespace(bucket, create=True) as db:
            obj.initialize(db)
        return empty(Location=mount + "/" + bucket)
    if not key and method == "DELETE":
        body.small()
        with namespace(bucket, remove=True):
            pass
        return empty(204)
    db = stack.enter_context(namespace(bucket))
    obj.initialize(db)
    db.execute("BEGIN" if method in ("GET", "HEAD") else "BEGIN IMMEDIATE")
    # Native files predating S3 metadata inherit the namespace timestamp.
    stamp = int((volumes.MOUNT / "namespaces" / (bucket + ".sqlite")).stat().st_mtime)
    if not key:
        if method == "HEAD":
            return empty()
        if method == "GET" and "location" in q:
            return xml(doc("LocationConstraint"))
        if method == "GET" and "uploads" in q:
            limit = number(q.get("max-uploads", 1000), 1, 1000)
            prefix = q.get("prefix", "")
            marker = q.get("key-marker", "")
            umarker = q.get("upload-id-marker", "")
            rows = db.execute(
                'SELECT key,id,created FROM s3_uploads WHERE substr(key,1,length(?))=? AND (key>? OR (key=? AND id>? AND ?!="")) ORDER BY key,id LIMIT ?',
                (prefix, prefix, marker, marker, umarker, umarker, limit + 1),
            ).fetchall()
            root = doc(
                "ListMultipartUploadsResult",
                Bucket=bucket,
                MaxUploads=limit,
                IsTruncated=str(len(rows) > limit).lower(),
            )
            for name, uid, created in rows[:limit]:
                fields(
                    ET.SubElement(root, "Upload"), Key=name, UploadId=uid, Initiated=iso(created)
                )
            if len(rows) > limit:
                fields(
                    root, NextKeyMarker=rows[limit - 1][0], NextUploadIdMarker=rows[limit - 1][1]
                )
            return xml(root)
        if method == "GET":
            return list_keys(db, bucket, q, stamp)
        if method == "POST" and "delete" in q:
            req = parse(body.small(), "Delete")
            items = req.findall("Object")
            if len(items) > 1000 or any(it.find("VersionId") is not None for it in items):
                raise S3Error("InvalidRequest")
            result = doc("DeleteResult")
            for it in items:
                name = it.findtext("Key", "")
                try:
                    obj.delete(db, name)
                except S3Error as e:
                    fields(ET.SubElement(result, "Error"), Key=name, Code=e.code, Message=e.message)
                else:
                    if req.findtext("Quiet", "false").lower() != "true":
                        fields(ET.SubElement(result, "Deleted"), Key=name)
            db.commit()
            return xml(result)
        raise S3Error("MethodNotAllowed", 405)
    obj.key_parts(key)
    if "uploadId" in q or "uploads" in q:
        result = multipart(db, bucket, key, q, h, body, method)
    elif method in ("GET", "HEAD"):
        return read_object(db, key, method, h, stamp)
    elif method == "PUT":
        precondition(db, key, h, stamp)
        if "x-amz-copy-source" in h:
            body.small()
            result = copy(db, bucket, key, h, stamp, stack)
        else:
            node = obj.hide(db)
            etag, _ = obj.put_blocks(db, node, body.chunks())
            obj.publish(db, key, node, etag, metadata(h))
            result = empty(ETag='"' + etag + '"')
    elif method == "DELETE":
        body.small()
        precondition(db, key, h, stamp)
        obj.delete(db, key)
        result = empty(204)
    else:
        raise S3Error("MethodNotAllowed", 405)
    db.commit()
    return result


def application(env, start_response):
    method = env["REQUEST_METHOD"]
    request_id = uuid.uuid4().hex
    with ExitStack() as stack:
        try:
            target = env["RAW_URI"]
            raw, _, query = target.partition("?")
            if not raw.startswith("/") or raw.startswith("//"):
                raise S3Error("InvalidURI", 404)
            mount = "/s3" if raw == "/s3" or raw.startswith("/s3/") else ""
            headers = {
                k[5:].lower().replace("_", "-"): v for k, v in env.items() if k.startswith("HTTP_")
            }
            for k in ("CONTENT_LENGTH", "CONTENT_TYPE"):
                if env.get(k):
                    headers[k.lower().replace("_", "-")] = env[k]
            digest = verify(method, target, headers, credentials())
            route = unquote(raw[len(mount) + 1 :], encoding="utf-8", errors="strict")
            params = [
                (k, v)
                for k, v in parse_qsl(query, keep_blank_values=True)
                if not k.startswith("X-Amz-") and k != "x-id"
            ]
            if len(dict(params)) != len(params):
                raise S3Error("InvalidArgument")
            result = dispatch(
                method,
                route,
                dict(params),
                headers,
                Payload(env["wsgi.input"], headers, digest),
                stack,
                mount,
            )
        except (S3Error, WorkspaceError, OSError, sqlite3.Error, ValueError) as exc:
            if isinstance(exc, S3Error):
                err = exc
            elif isinstance(exc, WorkspaceError):
                err = S3Error(*ERRORS.get(str(exc), ("InternalError", 500)))
            elif isinstance(exc, (sqlite3.Error, OSError)):
                full = getattr(exc, "errno", None) in (
                    errno.ENOSPC,
                    errno.EDQUOT,
                ) or "disk is full" in str(exc)
                err = S3Error(
                    "InsufficientStorage" if full else "ServiceUnavailable", 507 if full else 503
                )
            else:
                err = S3Error("InvalidArgument")
            result = xml(
                fields(
                    ET.Element("Error"), Code=err.code, Message=err.message, RequestId=request_id
                ),
                err.status,
            )
        status, headers, body = result
        start_response(
            f"{status} {HTTPStatus(status).phrase}",
            list(headers.items()) + [("x-amz-request-id", request_id)],
        )
        if method != "HEAD":
            yield from body
