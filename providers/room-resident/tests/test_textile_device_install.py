"""No hardware or remote connection is used by this release staging test."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

import textile_device_install as install
import textile_session_placement as place
from textile_gpu_local import eligible


def digest(b):
    return sha256(b).hexdigest()


class DeviceStaging(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        base = patch.object(install, "ROOT", self.root)
        base.start()
        self.addCleanup(base.stop)
        self.data = b"non-executable test payload"
        self.sha = digest(self.data)
        identity = dict(kernel="c"*64, protocol="variational-v2", sha256=self.sha)
        self.manifest = dict(kernel="c"*64, cuda=dict(identity, qualification=identity))
        raw = json.dumps(self.manifest).encode()
        self.bundle = digest(raw)
        folder = self.root / "textile" / self.bundle
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_bytes(raw)

    def test_atomic_replay_and_no_replacement(self):
        target = self.root / "gpu" / self.sha
        for _ in range(2):
            install.install(BytesIO(self.data), self.bundle, self.sha)
            self.assertEqual(target.read_bytes(), self.data)
            self.assertEqual(target.stat().st_mode & 0o777, 0o500)
        target.chmod(0o700)
        target.write_bytes(b"other")
        with self.assertRaises(ValueError):
            install.install(BytesIO(self.data), self.bundle, self.sha)
        self.assertEqual(target.read_bytes(), b"other")
        target.unlink()
        target.symlink_to(self.root / "missing")
        with self.assertRaises(ValueError):
            install.install(BytesIO(self.data), self.bundle, self.sha)
        self.assertTrue(target.is_symlink())

    def test_bad_source_or_manifest_never_published(self):
        with self.assertRaises(ValueError):
            install.install(BytesIO(b"other"), self.bundle, self.sha)
        self.assertFalse((self.root / "gpu" / self.sha).exists())
        with self.assertRaises(ValueError):
            install.install(BytesIO(self.data), self.bundle, digest(b"x"))
        (self.root / "textile" / self.bundle / "manifest.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            install.install(BytesIO(self.data), self.bundle, self.sha)

    def test_stage_opt_in_and_cpu_fallback(self):
        p = place.Placement.__new__(place.Placement)
        p.settings = {}
        p.lock = threading.Lock()
        p.pending, p.prepared = set(), set()
        p.catalog, p.source = self.root / "owner", Path(__file__).resolve().parents[1]
        p.manifest, p.bundle, p.memory = self.manifest, self.bundle, 4096
        p.release = dict(installer_sha256=digest((p.source / "textile_session_install.py").read_bytes()))
        p._matches = lambda: True
        h = types.SimpleNamespace(key="existing", instance={})
        target = p.catalog / "gpu" / self.sha
        target.parent.mkdir(parents=True)
        target.write_bytes(self.data)
        with patch.object(place.cpu, "current", return_value=True), \
             patch.object(place.cpu, "measure", return_value=dict(cpu=1, memory=8192, pressure=False)), \
             patch.object(place.vast, "ssh_args", return_value=[]), \
             patch.object(place.vast, "run_ssh", return_value='{"node":true,"bundle":true}') as call:
            def check_cpu():
                p.prepared.clear()
                call.reset_mock()
                p._stage(h)
                self.assertIn(h.key, p.prepared)
                self.assertEqual(call.call_count, 1)
            check_cpu()
            p.release["cuda_installer_sha256"] = digest(Path(install.__file__).read_bytes())
            target.unlink()
            check_cpu()
            target.write_bytes(b"wrong")
            check_cpu()
            target.write_bytes(self.data)
            call.side_effect = ['{"node":true,"bundle":true}', OSError("device copy unavailable")]
            p.prepared.clear()
            p._stage(h)
            self.assertIn(h.key, p.prepared)
            self.assertEqual(call.call_args.kwargs["data"], self.data)
            self.assertTrue(call.call_args.args[1].endswith(self.bundle+" "+self.sha))

    def test_metal_cannot_run_incompatible_protocol(self):
        files = {"textile_gpu.mjs": "d"*64, "native/textile_gpu/candidates.cpp": "c"*64}
        kernel = digest(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())
        q = dict(kernel=kernel, sha256=self.sha, ordered_exact=True, cpu_wall_ms=2,
                 metal_wall_ms=1, accepted_seconds=1)
        m = dict(kernel=kernel, files=files, metal=dict(kernel=kernel, machine="example",
                 buffer_bytes=1, sha256=self.sha, source_sha256="c"*64, qualification=q))
        self.assertIsNotNone(eligible(m, 4096, "example"))
        q["protocol"] = "variational-v2"
        self.assertIsNone(eligible(m, 4096, "example"))
        m["metal"]["protocol"] = q.pop("protocol")
        self.assertIsNone(eligible(m, 4096, "example"))
