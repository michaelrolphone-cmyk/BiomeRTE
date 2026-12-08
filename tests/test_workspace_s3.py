"""Run the real S3 client through the WSGI entry point against an isolated namespace."""

import base64
import hashlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.request import urlopen
from wsgiref.simple_server import make_server, WSGIRequestHandler

HERE = Path(__file__).resolve().parents[1] / "providers/mac-storage"
sys.path.insert(0, str(HERE))


class Handler(WSGIRequestHandler):
    def get_environ(self):
        env = super().get_environ()
        env["RAW_URI"] = self.path
        size = int(env.get("CONTENT_LENGTH") or 0)
        env["test.input"] = io.BytesIO(self.rfile.read(size))
        return env

    def log_message(self, *args):
        pass


@unittest.skipUnless(
    importlib.util.find_spec("boto3"), "install providers/mac-storage/s3-requirements.txt"
)
class S3Integration(unittest.TestCase):
    def setUp(self):
        import boto3
        from botocore.config import Config
        from botocore.exceptions import ClientError
        import volumes, workspace_s3, workspace_s3_config

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        self.addCleanup(mock.patch.stopall)
        self.mounted = mock.Mock(return_value=True)
        mock.patch.multiple(volumes, BASE=root, MOUNT=root, mounted=self.mounted).start()
        self.identity = workspace_s3_config.install_credentials()

        def handle(env, start_response):
            env["wsgi.input"] = env.pop("test.input")
            return workspace_s3.application(env, start_response)

        self.server = make_server("127.0.0.1", 0, handle, handler_class=Handler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/s3"
        self.client = boto3.client(
            "s3",
            endpoint_url=self.url,
            region_name="us-east-1",
            aws_access_key_id=self.identity[0],
            aws_secret_access_key=self.identity[1],
            config=Config(signature_version="s3v4", retries={"total_max_attempts": 1}),
        )
        self.error = ClientError
        self.bucket = "biome-test"
        self.client.create_bucket(Bucket=self.bucket)

    def test_generated_url_uses_the_signed_dns_authority(self):
        import json
        import volumes
        from workspace_s3_config import presign, settings

        mixed = self.url.replace("127.0.0.1", "MiXeD.Example")
        (volumes.BASE / "s3.json").write_text(json.dumps({"lan": mixed, "gateway": mixed}))
        target = presign(
            {"operation": "get_object", "bucket": self.bucket, "key": "key", "route": "lan"}
        )
        self.assertIn("mixed.example", settings()["lan"])
        self.assertIn("://mixed.example:", target["url"])
        self.assertTrue(target["url"].startswith(settings()["lan"] + "/" + self.bucket + "/key?"))
        self.assertFalse(settings()["lan"].endswith("/s3"))

    def test_service_root_and_legacy_endpoint_share_signed_bucket_and_object_routes(
        self,
    ):
        import boto3
        from botocore.config import Config
        from urllib.error import HTTPError

        origin = self.url.removesuffix("/s3")
        root = boto3.client(
            "s3",
            endpoint_url=origin,
            region_name="us-east-1",
            aws_access_key_id=self.identity[0],
            aws_secret_access_key=self.identity[1],
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        self.assertEqual(
            [b["Name"] for b in root.list_buckets()["Buckets"]], [self.bucket]
        )
        self.assertEqual(root.create_bucket(Bucket="s3drive")["Location"], "/s3drive")
        args = {"Bucket": "s3drive", "Key": "space +//document"}
        root.put_object(**args, Body=b"across")
        self.assertEqual(self.client.get_object(**args)["Body"].read(), b"across")
        signed = root.generate_presigned_url("get_object", Params=args)
        with urlopen(signed) as response:
            self.assertEqual(response.read(), b"across")
        with self.assertRaises(HTTPError) as error:
            urlopen(signed.replace(origin + "/", origin + "/s3/", 1))
        self.assertEqual(error.exception.code, 403)

    def test_paginated_bucket_discovery_with_region_prefix_and_invalid_token(self):
        for name in ("and-alpha", "and-bravo", "and-charlie"):
            self.client.create_bucket(Bucket=name)
        pages = list(
            self.client.get_paginator("list_buckets").paginate(
                Prefix="and-",
                BucketRegion="us-east-1",
                PaginationConfig={"PageSize": 2},
            )
        )
        self.assertEqual(
            [[b["Name"] for b in p["Buckets"]] for p in pages],
            [["and-alpha", "and-bravo"], ["and-charlie"]],
        )
        self.assertEqual(pages[1]["Prefix"], "and-")
        self.assertEqual(pages[0]["Buckets"][0]["BucketRegion"], "us-east-1")
        self.assertNotIn("ContinuationToken", pages[-1])
        with self.assertRaises(self.error) as error:
            self.client.list_buckets(ContinuationToken="invalid!")
        self.assertEqual(
            error.exception.response["ResponseMetadata"]["HTTPStatusCode"], 400
        )

    def test_existing_native_file_and_both_writers(self):
        from workspace_db import namespace, storage

        with namespace(self.bucket) as db:
            h = storage.dispatch(db, "open", {"path": "legacy", "mode": "x+"})["result"]["handle"]
            storage.dispatch(
                db, "write", {"handle": h, "data": base64.b64encode(b"native").decode()}
            )
            storage.dispatch(db, "close", {"handle": h})
        self.assertEqual(
            self.client.get_object(Bucket=self.bucket, Key="legacy")["Body"].read(), b"native"
        )
        key = "folder/sp ace+%/å?"
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=b"123456", Metadata={"demo": "yes"}
        )
        with namespace(self.bucket) as db:
            h = storage.dispatch(db, "open", {"path": key, "mode": "r+"})["result"]["handle"]
            self.assertEqual(
                base64.b64decode(storage.dispatch(db, "read", {"handle": h})["result"]["data"]),
                b"123456",
            )
            storage.dispatch(db, "write", {"handle": h, "offset": 0, "data": "YWI="})
            storage.dispatch(db, "close", {"handle": h})
        get = self.client.get_object(Bucket=self.bucket, Key=key, Range="bytes=0-2")
        self.assertEqual(get["Body"].read(), b"ab3")
        self.assertEqual(get["ETag"], '"' + hashlib.md5(b"ab3456").hexdigest() + '"')

    def test_pagination_flat_keys_and_presign(self):
        names = ["a", "a/b", "a//c", "a/", "file+ space%", "z"]
        for name in names:
            self.client.put_object(Bucket=self.bucket, Key=name, Body=name.encode())
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, PaginationConfig={"PageSize": 2}
        )
        self.assertEqual([v["Key"] for p in pages for v in p["Contents"]], sorted(names))
        url = self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": names[-2]}
        )
        with urlopen(url) as reply:
            self.assertEqual(reply.read(), names[-2].encode())
        with self.assertRaises(Exception) as e:
            urlopen(url.replace("file", "other", 1))
        self.assertEqual(e.exception.code, 403)
        self.client.copy_object(
            Bucket=self.bucket, Key="copy", CopySource={"Bucket": self.bucket, "Key": names[-2]}
        )
        self.client.delete_objects(
            Bucket=self.bucket, Delete={"Objects": [{"Key": k} for k in names + ["copy"]]}
        )
        self.client.delete_bucket(Bucket=self.bucket)

    def test_multipart_replacement_and_checksum_failure(self):
        args = dict(Bucket=self.bucket, Key="multipart")
        uid = self.client.create_multipart_upload(**args)["UploadId"]
        self.client.upload_part(**args, UploadId=uid, PartNumber=1, Body=b"old")
        first = b"1" * (5 * 1024**2 + 13)
        parts = []
        for i, b in enumerate([first, b"last"], 1):
            r = self.client.upload_part(**args, UploadId=uid, PartNumber=i, Body=b)
            parts.append({"ETag": r["ETag"], "PartNumber": i})
        self.client.complete_multipart_upload(
            **args, UploadId=uid, MultipartUpload={"Parts": parts}
        )
        self.assertEqual(self.client.get_object(**args)["Body"].read(), first + b"last")
        with self.assertRaises(self.error):
            self.client.put_object(
                **args, Body=b"bad", ContentMD5=base64.b64encode(bytes(16)).decode()
            )
        self.assertEqual(self.client.head_object(**args)["ContentLength"], len(first) + 4)
        uid = self.client.create_multipart_upload(**args)["UploadId"]
        self.client.abort_multipart_upload(**args, UploadId=uid)
        self.mounted.return_value = False
        with self.assertRaises(self.error) as e:
            self.client.list_buckets()
        self.assertEqual(e.exception.response["ResponseMetadata"]["HTTPStatusCode"], 503)


if __name__ == "__main__":
    unittest.main()
