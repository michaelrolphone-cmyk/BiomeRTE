"""Bounded streaming of native and AWS unsigned-trailer request bodies."""

import base64
import hashlib
import hmac
import re
import zlib

from awscrt import checksums
from s3_signature import S3Error

BLOCK = 65536


class Payload:
    def __init__(self, stream, headers, payload_hash):
        self.stream, self.headers, self.payload_hash = stream, headers, payload_hash

    def chunks(self):
        headers = self.headers
        aws_chunked = "aws-chunked" in headers.get("content-encoding", "").lower().split(",")
        if self.payload_hash != "UNSIGNED-PAYLOAD" and not re.fullmatch(
            "[0-9a-fA-F]{64}", self.payload_hash
        ):
            if self.payload_hash != "STREAMING-UNSIGNED-PAYLOAD-TRAILER" or not aws_chunked:
                raise S3Error("NotImplemented", 501, "Unsupported S3 streaming signature")
        sha, md5, sha1, crc, size = hashlib.sha256(), hashlib.md5(), hashlib.sha1(), 0, 0
        trailers = {}
        checks = set(headers) | {
            s.strip().lower() for s in headers.get("x-amz-trailer", "").split(",")
        }
        crc32c = crc64 = 0
        source = (
            self._aws_chunks(trailers)
            if aws_chunked
            else iter(lambda: self.stream.read(BLOCK), b"")
        )
        for piece in source:
            md5.update(piece)
            sha.update(piece)
            sha1.update(piece)
            crc = zlib.crc32(piece, crc)
            if "x-amz-checksum-crc32c" in checks:
                crc32c = checksums.crc32c(piece, crc32c)
            if "x-amz-checksum-crc64nvme" in checks:
                crc64 = checksums.crc64nvme(piece, crc64)
            size += len(piece)
            yield piece
        length = headers.get("x-amz-decoded-content-length" if aws_chunked else "content-length")
        if length is not None and int(length) != size:
            raise S3Error("IncompleteBody")
        if re.fullmatch("[0-9a-fA-F]{64}", self.payload_hash) and not hmac.compare_digest(
            sha.hexdigest(), self.payload_hash.lower()
        ):
            raise S3Error("XAmzContentSHA256Mismatch")
        expected = {**headers, **trailers}
        digests = {
            "content-md5": md5.digest(),
            "x-amz-checksum-sha256": sha.digest(),
            "x-amz-checksum-crc32c": crc32c.to_bytes(4, "big"),
            "x-amz-checksum-crc64nvme": crc64.to_bytes(8, "big"),
            "x-amz-checksum-sha1": sha1.digest(),
            "x-amz-checksum-crc32": crc.to_bytes(4, "big"),
        }
        for k in expected:
            if (
                k.startswith("x-amz-checksum-")
                and k not in digests
                and k
                not in ("x-amz-checksum-mode", "x-amz-checksum-type", "x-amz-checksum-algorithm")
            ):
                raise S3Error("NotImplemented", 501, "Unsupported checksum algorithm")
        for k, digest in digests.items():
            if k in expected and not hmac.compare_digest(
                base64.b64encode(digest).decode(), expected[k]
            ):
                raise S3Error("BadDigest")

    def _aws_chunks(self, trailers):
        while True:
            line = self.stream.readline(128)
            if not re.fullmatch(rb"[0-9a-fA-F]{1,16}\r\n", line):
                raise S3Error("InvalidRequest")
            left = int(line, 16)
            if not left:
                break
            while left:
                data = self.stream.read(min(BLOCK, left))
                if not data:
                    raise S3Error("IncompleteBody")
                left -= len(data)
                yield data
            if self.stream.read(2) != b"\r\n":
                raise S3Error("IncompleteBody")
        announced = {
            x.strip().lower() for x in self.headers.get("x-amz-trailer", "").split(",") if x.strip()
        }
        while True:
            line = self.stream.readline(2048)
            if line == b"\r\n":
                break
            if not line.endswith(b"\r\n") or b":" not in line:
                raise S3Error("IncompleteBody")
            name, _, value = line[:-2].partition(b":")
            key = name.decode("ascii").lower()
            if key not in announced or key in trailers or not key.startswith("x-amz-checksum-"):
                raise S3Error("InvalidRequest")
            trailers[key] = value.decode("ascii").strip()
        if trailers.keys() != announced or self.stream.read(1):
            raise S3Error("IncompleteBody")

    def small(self, limit=2 * 1024 * 1024):
        data = bytearray()
        for chunk in self.chunks():
            if len(data) + len(chunk) > limit:
                raise S3Error("EntityTooLarge", 413)
            data.extend(chunk)
        return bytes(data)
