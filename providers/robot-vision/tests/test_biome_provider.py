"""Adapter boundary tests: coherence, artifact integrity, isolation, and lifecycle."""
import base64
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler
import io
import json
import os
from pathlib import Path
import plistlib
import socket
import socketserver
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import biome_provider as adapter
import install_provider as installer


class FakeRemote:
    def __init__(self, bad_checksum=False):
        self.calls = []
        self.bad_checksum = bad_checksum

    def call(self, name, args, rid=None):
        self.calls.append((name, args))
        data = base64.b64decode(args["data"])
        return {"sha256": "0" * 64 if self.bad_checksum else hashlib.sha256(data).hexdigest()}


class FakeClient:
    def __init__(self, response):
        self.response, self.calls = response, []

    def query(self, operation, inputs):
        self.calls.append((operation, inputs))
        return self.response


class QueryTests(unittest.TestCase):
    def test_light_command_receipt_records_controller_envelope(self):
        action = {"contract": "robot.camera.light.set:1", "inputs": {"on": False},
                  "operation": "light-off", "request_actor": "verified-actor", "lease": "lease-one"}
        client = FakeClient({"availability": "available"})
        reply = adapter.execute(action, {}, FakeRemote(), client)["result"]
        self.assertEqual(client.calls, [("robot.camera.light.set", {"on": False})])
        self.assertEqual(reply["request_audit"], {"operation": "light-off", "lease": "lease-one",
                                                 "request_actor": "verified-actor"})


    def test_sensor_offer_effects_match_read_and_command_implementations(self):
        for robot in ("rover", "spider"):
            cfg = {"provider": "test", "resource": robot, "slots": 4, "robot_id": robot}
            for contract in adapter.CONTRACTS:
                value = adapter.offer(cfg, contract, "ready")
                settings = value.get("configuration", {})
                if value["resource"] == robot:
                    self.assertEqual((value["capacity"], settings["guard_layout"]), (5, "reader_slots"))
                if contract in adapter.MUTATING_CONTRACTS or contract.startswith((
                        "robot.world.places.set", "robot.navigate.", "robot.run.",
                        "robot.explore.")):
                    self.assertIsNot(settings.get("write"), False, contract)
                else:
                    self.assertIs(settings.get("write"), False, contract)

    def test_spider_model_offers_reuse_deployed_immutable_contracts(self):
        from biomerte.providers import contract_record
        from biomerte.store import digest
        cfg = {"provider": "test", "resource": "spider", "slots": 2,
               "robot_id": "spider", "model": "lafvin-spider"}
        expected = {
            "robot.body.model:1": ("be1a330a252155b3655a24261cb2ef6d26a5476e4c10d725a1e655d306b29dac", "geometry"),
            "robot.control.model:1": ("5624c7c24877721c9019eee243664370a468d7d218069ac5c082a1c5abd271e3", "gait"),
        }
        for name, (fingerprint, term) in expected.items():
            self.assertEqual(digest(contract_record(**adapter.CONTRACTS[name])), fingerprint)
            self.assertIn(term, adapter.offer(cfg, name, "ready")["usage"]["before"])

    def payload(self, data=b"jpeg-test-frame"):
        return {
            "snapshot_id": "snapshot-7", "map_id": "persistent-map", "map_revision": 11,
            "pose": {"frame_id": "frame-7", "state": "unlocalized"},
            "frame": {"frame_id": "frame-7", "captured_at": "2026-11-09T00:00:00Z",
                      "data_base64": base64.b64encode(data).decode(),
                      "sha256": hashlib.sha256(data).hexdigest()},
        }

    def test_default_snapshot_is_coherent_and_never_uploads_image(self):
        payload = self.payload()
        client, remote = FakeClient(payload), FakeRemote()
        result = adapter.execute({"contract": "robot.vision.snapshot:1", "inputs": {}},
                                 {}, remote, client)["result"]
        self.assertEqual(client.calls, [("robot.vision.snapshot", {})])
        self.assertEqual(result["snapshot_id"], "snapshot-7")
        self.assertEqual(result["map_revision"], 11)
        self.assertEqual(result["pose"]["frame_id"], result["frame"]["frame_id"])
        self.assertNotIn("data_base64", result["frame"])
        self.assertEqual(remote.calls, [])
        self.assertIn("data_base64", payload["frame"], "Do not mutate the service's retained snapshot.")

    def test_requested_image_uploads_verified_bounded_chunks(self):
        data = bytes(range(256)) * 401
        remote = FakeRemote()
        result = adapter.execute(
            {"contract": "robot.vision.snapshot:1", "inputs": {"snapshot_id": "snapshot-7", "include_frame": True}},
            {}, remote, FakeClient(self.payload(data)))["result"]
        artifact = result["frame"]["artifact"]
        reconstructed = b"".join(base64.b64decode(args["data"]) for _, args in remote.calls)
        self.assertEqual(reconstructed, data)
        self.assertEqual(artifact["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(artifact["size"], len(data))
        self.assertEqual(result["frame"]["byte_count"], len(data))
        self.assertEqual(sum(chunk["size"] for chunk in artifact["chunks"]), len(data))
        self.assertTrue(all(chunk["size"] <= adapter.CHUNK_BYTES for chunk in artifact["chunks"]))
        self.assertNotIn("data_base64", json.dumps(result))

    def test_frame_operation_uploads_only_its_exact_image(self):
        payload = self.payload()
        payload["debug"] = [{"data_base64": "never-forward-me"}]
        remote = FakeRemote()
        result = adapter.execute({"contract": "robot.vision.frame:1", "inputs": {"frame_id": "frame-7"}},
                                 {}, remote, FakeClient(payload))["result"]
        self.assertEqual(len(remote.calls), 1)
        self.assertEqual(result["frame"]["frame_id"], "frame-7")
        self.assertNotIn("data_base64", json.dumps(result))

    def test_corrupt_chunk_reply_and_local_digest_are_rejected(self):
        with self.assertRaisesRegex(adapter.ServiceError, "chunk checksum"):
            adapter.externalize_frame(self.payload(), FakeRemote(True), True)
        payload = self.payload()
        payload["frame"]["sha256"] = "wrong"
        remote = FakeRemote()
        with self.assertRaisesRegex(adapter.ServiceError, "frame checksum"):
            adapter.externalize_frame(payload, remote, True)
        self.assertEqual(remote.calls, [])

    def test_invalid_inline_image_is_not_misrepresented_as_artifact(self):
        payload = self.payload()
        payload["frame"]["data_base64"] = "not base64!"
        with self.assertRaises(adapter.ServiceError):
            adapter.externalize_frame(payload, FakeRemote(), True)

    def test_advertisement_requires_service_supported_operation(self):
        self.assertEqual(adapter.supported_contracts({}), set())
        status = {"capabilities": ["robot.vision.status", "robot.map.read:1", "robot.map.open:2", "robot.drive:1"]}
        self.assertEqual(adapter.supported_contracts(status),
                         {"robot.vision.status:1", "robot.map.read:1"})

    def test_handled_query_error_does_not_poison_worker_slot(self):
        output = io.StringIO()
        with mock.patch.object(adapter, "load_config", return_value={}), \
                mock.patch.object(adapter, "Remote"), \
                mock.patch.object(adapter, "execute", side_effect=adapter.ServiceError("uncalibrated", "Need intrinsics.")), \
                mock.patch.object(sys, "stdin", io.StringIO('{"operation":"query-1","inputs":{}}')), \
                contextlib.redirect_stdout(output):
            code = adapter.main(["execute", "--contract", "robot.vision.project_ground:1"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["result"]["error"]["code"], "uncalibrated")

    def test_mutation_transport_error_reports_unknown_effect(self):
        output = io.StringIO()
        with mock.patch.object(adapter, "load_config", return_value={}), \
                mock.patch.object(adapter, "Remote"), \
                mock.patch.object(adapter, "execute", side_effect=adapter.ServiceError("service_unavailable", "Unavailable.")), \
                mock.patch.object(sys, "stdin", io.StringIO('{"operation":"mutation-1","inputs":{}}')), \
                contextlib.redirect_stdout(output):
            self.assertEqual(adapter.main(["execute", "--contract", "robot.map.create:1"]), 0)
        self.assertEqual(json.loads(output.getvalue())["result"]["error"]["effect"], "unknown")



class ScaleContractTests(unittest.TestCase):
    """Public contract compatibility and mutation/telemetry boundary regressions."""
    NEW_CONTRACTS = {
        "robot.map.scale.start:1", "robot.map.scale.status:1",
        "robot.map.scale.capture:1", "robot.map.scale.fit:1",
        "robot.map.scale.apply:1", "robot.map.scale.cancel:1",
        "robot.map.scale.reference:1", "robot.map.metric.read:1",
    }

    @classmethod
    def setUpClass(cls):
        repo = str(Path(__file__).resolve().parents[3])
        with mock.patch.object(sys, "path", [repo] + sys.path):
            from biomerte.api import schema, validate
            from biomerte.store import Fault
        cls.schema = staticmethod(schema)
        cls.validate = staticmethod(validate)
        cls.fault = Fault

    def test_original_thirteen_v1_contracts_are_immutable(self):
        # Explicit published schemas remain stable as unrelated contracts are added.
        baseline = json.loads((Path(__file__).parent / "fixtures" /
                               "original-v1-contract-schemas.json").read_text())
        self.assertEqual(len(baseline), 13)
        legacy = {name: adapter.CONTRACTS[name] for name in baseline}
        self.assertEqual(legacy, baseline)
        encoded = json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(), "c8f552dc9a2ca49d35f641e4f5dc0c729a84bcbe13195da5aeac64207c540189")

    def valid_inputs(self):
        return {
            "robot.map.scale.start:1": {
                "method": "checkerboard",
                "reference": {"inner_corners": [9, 6], "square_size_m": 0.020,
                              "size_verified": False, "stationary": True,
                              "measurement_source": "nominal design"},
                "policy": {}, "auto_capture": True, "auto_apply": False},
            "robot.map.scale.status:1": {"session_id": "s", "map_id": "m",
                                       "include_observations": True},
            "robot.map.scale.capture:1": {"session_id": "s", "snapshot_id": "snap",
                                        "role": "validation", "label": "validation_start"},
            "robot.map.scale.fit:1": {"session_id": "s", "distance_m": 3,
                                    "validation_distance_m": 1.25},
            "robot.map.scale.apply:1": {"session_id": "s"},
            "robot.map.scale.cancel:1": {"session_id": "s"},
            "robot.map.scale.reference:1": {"session_id": "s", "reference": {
                "inner_corners": [9, 6], "square_size_m": 0.0198,
                "size_verified": True, "measurement_source": "measured test fixture",
                "stationary": True}},
            "robot.map.metric.read:1": {"map_id": "m", "revision": 12, "attachment_id": "a",
                                      "bounds": {"min_x": -1, "min_y": -1,
                                                 "max_x": 2, "max_y": 2},
                                      "kinds": ["sparse_point"], "cursor": {
                                          "query": {"map_id": "m", "revision": 12,
                                                    "attachment_id": "a", "bounds": None,
                                                    "kinds": ["sparse_point"], "solution_id": "s1"},
                                          "native_cursor": {"query": {"map_id": "m", "revision": 12,
                                                                       "bounds": None, "kinds": ["sparse_point"]},
                                                            "offset": 1}}, "limit": 50},
        }
    def test_scale_inputs_validate_through_the_actual_controller(self):
        valid = self.valid_inputs()
        required = {
            "robot.map.scale.start:1": {"method"},
            "robot.map.scale.capture:1": {"session_id", "snapshot_id"},
            "robot.map.scale.fit:1": {"session_id"},
            "robot.map.scale.apply:1": {"session_id"},
            "robot.map.scale.cancel:1": {"session_id"},
            "robot.map.scale.reference:1": {"session_id", "reference"},
        }
        for name, inputs in valid.items():
            with self.subTest(contract=name):
                parsed = self.schema(adapter.CONTRACTS[name]["inputs"])
                self.validate(parsed, inputs)
                self.assertEqual({key for key, spec in parsed.items() if spec["required"]},
                                 required.get(name, set()))
                self.assertEqual(adapter.CONTRACTS[name]["outputs"], {"result": "obj"})
                for missing in required.get(name, set()):
                    with self.assertRaises(self.fault):
                        self.validate(parsed, {k: v for k, v in inputs.items() if k != missing})
        fit = self.schema(adapter.CONTRACTS["robot.map.scale.fit:1"]["inputs"])
        self.validate(fit, {"session_id": "s", "distance_m": 3.125})
        for field in ("distance_m", "validation_distance_m"):
            for wrong in (True, "3.0", None, {}):
                with self.subTest(field=field, wrong=wrong), self.assertRaises(self.fault):
                    self.validate(fit, {"session_id": "s", field: wrong})

    def test_new_contracts_are_advertised_only_when_service_supports_them(self):
        legacy = set(adapter.CONTRACTS) - self.NEW_CONTRACTS
        self.assertEqual(adapter.supported_contracts({"capabilities": list(legacy)}), legacy)
        all_names = [spec["name"] for spec in adapter.CONTRACTS.values()]
        self.assertEqual(adapter.supported_contracts({"capabilities": all_names}),
                         set(adapter.CONTRACTS))
        self.assertEqual(adapter.supported_contracts({"capabilities": [
            "robot.map.scale.fit:2", "robot.drive:1"]}), set())

    def test_scale_evidence_inputs_and_result_wrapper_are_preserved(self):
        for contract in sorted(self.NEW_CONTRACTS):
            with self.subTest(contract=contract):
                inputs = self.valid_inputs()[contract]
                response = {"session_id": "scale-session", "state": "provisional",
                            "metric_scale": {"availability": "unavailable",
                                             "reason": "reference_size_unverified"},
                            "evidence": {"source_frame_id": "f9", "keyframe_id": "kf7",
                                         "data_base64": "must-not-leave-local-service"}}
                client, remote = FakeClient(response), FakeRemote()
                result = adapter.execute({"contract": contract, "inputs": inputs}, {}, remote, client)
                self.assertEqual(set(result), {"result"})
                self.assertEqual(client.calls, [(contract.rsplit(":", 1)[0], inputs)])
                self.assertEqual(result["result"]["state"], "provisional")
                self.assertEqual(result["result"]["metric_scale"], response["metric_scale"])
                self.assertEqual(result["result"]["evidence"]["source_frame_id"], "f9")
                self.assertNotIn("data_base64", json.dumps(result))
                self.assertEqual(remote.calls, [])
                self.assertIn("data_base64", response["evidence"])


    def test_returned_metric_cursor_validates_and_reaches_service_unchanged(self):
        returned_cursor = {
            "query": {"map_id": "m", "revision": 12, "attachment_id": "a",
                      "bounds": None, "kinds": ["sparse_point"], "solution_id": "solution-one"},
            "native_cursor": {
                "query": {"map_id": "m", "revision": 12, "bounds": None,
                          "kinds": ["sparse_point"]},
                "offset": 1},
        }
        first_page = {
            "map_id": "m", "revision": 12, "attachment_id": "a",
            "entities": [{"kind": "sparse_point", "entity_id": "p1",
                          "data": {"xyz": [0.5, 0, 1]}}],
            "next_cursor": returned_cursor,
        }
        first_result = adapter.execute(
            {"contract": "robot.map.metric.read:1",
             "inputs": {"map_id": "m", "revision": 12, "attachment_id": "a",
                        "kinds": ["sparse_point"], "limit": 1}},
            {}, FakeRemote(), FakeClient(first_page))["result"]
        inputs = {"cursor": first_result["next_cursor"], "limit": 1}
        parsed = self.schema(adapter.CONTRACTS["robot.map.metric.read:1"]["inputs"])
        self.validate(parsed, inputs)
        with self.assertRaises(self.fault):
            self.validate(parsed, {"cursor": json.dumps(returned_cursor)})
        second_page = {"map_id": "m", "revision": 12, "attachment_id": "a",
                       "entities": [], "next_cursor": None}
        client, remote = FakeClient(second_page), FakeRemote()
        result = adapter.execute({"contract": "robot.map.metric.read:1", "inputs": inputs},
                                 {}, remote, client)
        self.assertEqual(client.calls, [("robot.map.metric.read", {
            "cursor": returned_cursor, "limit": 1})])
        self.assertEqual(result, {"result": second_page})
        self.assertEqual(remote.calls, [])

    def test_metric_view_does_not_overwrite_raw_pose_or_revision(self):
        payload = {
            "map_id": "map-one", "map_revision": 18,
            "localization": {"units": "arbitrary", "position": [2, 0, 4]},
            "metric_localization": {"units": "m", "position": [0.5, 0, 1],
                                    "attachment_id": "scale-one", "map_revision": 18},
            "metric_scale": {"availability": "available", "attachment_id": "scale-one"},
        }
        for name in ("robot.vision.snapshot:1", "robot.vision.geometry:1",
                     "robot.vision.status:1", "robot.map.metric.read:1"):
            with self.subTest(contract=name):
                remote = FakeRemote()
                result = adapter.execute({"contract": name, "inputs": {}},
                                         {}, remote, FakeClient(payload))
                self.assertEqual(result, {"result": payload})
                self.assertEqual(remote.calls, [])

    def test_scale_transport_failures_retain_mutation_uncertainty(self):
        read_only = {"robot.map.scale.status:1", "robot.map.metric.read:1"}
        for contract in sorted(self.NEW_CONTRACTS):
            with self.subTest(contract=contract):
                output = io.StringIO()
                with mock.patch.object(adapter, "load_config", return_value={}), \
                        mock.patch.object(adapter, "Remote"), \
                        mock.patch.object(adapter, "execute", side_effect=adapter.ServiceError(
                            "service_unavailable", "Local response was lost.")), \
                        mock.patch.object(sys, "stdin", io.StringIO('{"inputs":{}}')), \
                        contextlib.redirect_stdout(output):
                    self.assertEqual(adapter.main(["execute", "--contract", contract]), 0)
                error = json.loads(output.getvalue())["result"]["error"]
                self.assertEqual(error["code"], "service_unavailable")
                if contract in read_only:
                    self.assertNotIn("effect", error)
                else:
                    self.assertEqual(error["effect"], "unknown")
                    self.assertIn("Inspect current state", error["next_action"])


class TemporaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rv-adapter-")
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.addCleanup(self.temp.cleanup)

    def config(self, **kwargs):
        return installer.make_config(self.root / "repo", self.root / "state",
                                     self.root / "gateway", {"site": "site-one"},
                                     {"node": "a" * 64}, **kwargs)


class LocalRouterInstallTests(TemporaryTests):
    def test_colocated_route_survives_reinstall_and_respects_explicit_remote_placement(self):
        local = "ws://127.0.0.1:8751"
        rover_state = self.root / "rover"
        rover_state.mkdir()
        spider_state = self.root / "state"
        spider_state.mkdir()
        (spider_state / "config.json").write_text(json.dumps({"robot": {"id": "spider", "model": "lafvin-spider"}}))
        manifest = rover_state / "provider-manifest.json"
        same = {"site": "site-one", "stream_local_router_url": local,
                "provider": hashlib.sha256(("biomerte/mac/robot-vision/v1/" + "a" * 64).encode()).hexdigest()}
        with mock.patch.object(installer, "DEFAULT_STATE", rover_state):
            manifest.write_text(json.dumps(same))
            inherited = self.config()
            self.assertEqual(inherited["stream_local_router_url"], local)
            remote = self.config(previous=inherited, stream_router="descriptor")
            self.assertIsNone(self.config(previous=remote)["stream_local_router_url"])
            manifest.write_text(json.dumps(dict(same, site="elsewhere")))
            self.assertIsNone(self.config()["stream_local_router_url"])
            self.assertEqual(self.config(previous=inherited)["stream_local_router_url"], local)
            with self.assertRaises(ValueError):
                self.config(stream_router="ws://remote.example")

class SocketTests(TemporaryTests):
    def make_server(self, response, status=200):
        events = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                events.append({"path": self.path, "body": data})
                encoded = json.dumps(response).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, *_args):
                pass

        path = self.root / "s"
        server = socketserver.UnixStreamServer(str(path), Handler)
        path.chmod(0o600)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def cleanup():
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.addCleanup(cleanup)
        return adapter.VisionClient(path, timeout=2), events

    def test_real_unix_http_uses_the_direct_service_envelope(self):
        client, events = self.make_server({"snapshot_id": "s1", "frame": {"frame_id": "f1"}})
        result = client.query("robot.vision.snapshot", {"snapshot_id": "s1"})
        self.assertEqual(result["snapshot_id"], "s1")
        self.assertEqual(events, [{"path": "/v1/query",
                                  "body": {"operation": "robot.vision.snapshot",
                                           "inputs": {"snapshot_id": "s1"}}}])

    def test_http_error_remains_an_explicit_domain_error(self):
        client, _ = self.make_server({"error": {"code": "uncalibrated", "message": "Need intrinsics."}}, 409)
        with self.assertRaises(adapter.ServiceError) as found:
            client.query("robot.vision.project_ground",
                         {"pixel": [2, 3], "confirmed_floor_contact": True})
        self.assertEqual(found.exception.code, "uncalibrated")

    def test_oversized_service_reply_is_bounded(self):
        client, _ = self.make_server({"payload": "x" * 100})
        with mock.patch.object(adapter, "MAX_RESPONSE_BYTES", 32), \
                self.assertRaises(adapter.ServiceError) as found:
            client.query("robot.vision.status", {})
        self.assertEqual(found.exception.code, "response_too_large")

    def test_socket_permissions_and_symlinks_are_rejected(self):
        path = self.root / "s"
        with socket.socket(socket.AF_UNIX) as local:
            local.bind(str(path))
            path.chmod(0o666)
            with self.assertRaises(adapter.ServiceError):
                adapter.check_socket(path)
            path.chmod(0o600)
            adapter.check_socket(path)
            link = self.root / "link"
            link.symlink_to(path)
            with self.assertRaises(adapter.ServiceError):
                adapter.check_socket(link)


class LifecycleTests(TemporaryTests):
    def test_own_provider_and_resource_are_stable_and_distinct(self):
        cfg = self.config()
        self.assertNotEqual(cfg["provider"], "a" * 64)
        self.assertTrue(cfg["resource"].startswith("robotvision.mac."))
        self.assertEqual(self.config(previous=cfg)["provider"], cfg["provider"])
        previous = dict(cfg, site="a-different-site")
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.config(previous=previous)

    def test_registration_record_is_durable_and_bound_to_own_authority(self):
        cfg = self.config()
        path = self.root / "registered.json"
        contracts = {"robot.vision.status:1", "robot.map.read:1"}
        adapter.write_registered(path, cfg, contracts)
        self.assertEqual(adapter.read_registered(path, cfg), contracts)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with self.assertRaisesRegex(RuntimeError, "another provider authority"):
            adapter.read_registered(path, dict(cfg, provider="other-provider"))

    def test_contracts_are_accepted_by_controller_schema(self):
        repo = str(Path(__file__).resolve().parents[3])
        with mock.patch.object(sys, "path", [repo] + sys.path):
            from biomerte.api import schema, validate
            from biomerte.capability_usage import published_usage
        parsed = {}
        for name, definition in adapter.CONTRACTS.items():
            with self.subTest(contract=name):
                parsed[name] = schema(definition["inputs"])
                validate(schema(definition["outputs"]), {"result": {}})
                guide = adapter.offer({"provider": "test-provider", "resource": "test-resource",
                                       "slots": 4}, name, "ready")["usage"]
                published_usage(dict(definition, inputs=parsed[name]), guide)
        validate(parsed["robot.vision.snapshot:1"], {})
        validate(parsed["robot.map.read:1"], {"limit": 5})
        validate(parsed["robot.vision.calibration:1"], {"action": "get"})
        self.assertFalse(parsed["robot.vision.snapshot:1"]["include_frame"]["required"])
        self.assertTrue(parsed["robot.map.changes:1"]["since_revision"]["required"])
        self.assertTrue(parsed["robot.vision.project_ground:1"]["confirmed_floor_contact"]["required"])

    def test_each_worker_offer_binds_its_contract_in_argv(self):
        cfg = self.config()
        offers = [item for item in adapter.worker_offers(cfg)
                  if not item.get('configuration', {}).get('stream_only')]
        self.assertCountEqual([item["contract"] for item in offers], adapter.CONTRACTS.keys())
        for item in offers:
            self.assertEqual(item["argv"][-2:], ["--contract", item["contract"]])
            self.assertEqual(item["argv"][0], cfg["python"])
            expected = cfg["resource"] + (".session" if item["contract"] == "robot.session.control:1" else "")
            self.assertEqual(item["resource"], expected)

    def test_worker_takes_custody_of_spider_motion_stream(self):
        from biomerte.worker import Worker

        cfg = dict(self.config(), resource='robotvision.test.spider', robot_id='spider', model='lafvin-spider')
        remote = mock.Mock(site='site', realm='site', node=cfg['provider'])
        worker = Worker(str(self.root / 'spider-worker.sqlite'), remote, adapter.worker_offers(cfg))
        self.addCleanup(worker.db.close)
        worker.fence({'resource': cfg['resource'] + '.motion', 'generation': 1, 'id': 'spider-lease'})
        remote.call.assert_called_once_with('cap.fenced', {
            'provider': cfg['provider'], 'lease': 'spider-lease', 'generation': 1})
        self.assertNotIn('robotvision.test.rover', worker.physical)

    def test_launch_agents_use_the_user_environment_and_separate_processes(self):
        cfg = self.config()
        jobs = installer.launch_agents(cfg, self.root)
        self.assertEqual(set(jobs), {"biome.robot-vision", "biome.robot-vision-provider"})
        for spec in jobs.values():
            self.assertEqual(spec["ProgramArguments"][0], str((self.root / "state/env/bin/python").resolve()))
            self.assertEqual(spec["EnvironmentVariables"]["HOME"], str(self.root))
            self.assertTrue(spec["KeepAlive"])
        self.assertIn("vision_service.py", jobs[installer.SERVICE_LABEL]["ProgramArguments"][1])
        self.assertIn("biome_provider.py", jobs[installer.PROVIDER_LABEL]["ProgramArguments"][1])
        self.assertNotEqual(jobs[installer.SERVICE_LABEL]["StandardOutPath"],
                            jobs[installer.PROVIDER_LABEL]["StandardOutPath"])

    def test_install_without_start_writes_private_files_and_does_not_launch(self):
        cfg = self.config()
        with mock.patch.object(installer, "validate_install"), mock.patch.object(installer.subprocess, "run") as run:
            result = installer.install(cfg, start=False, home=self.root)
        run.assert_not_called()
        self.assertFalse(result["started"])
        manifest = Path(cfg["state"]) / "provider-manifest.json"
        self.assertEqual(stat.S_IMODE(manifest.stat().st_mode), 0o600)
        self.assertEqual(json.loads(manifest.read_text())["provider"], cfg["provider"])
        for label in (installer.SERVICE_LABEL, installer.PROVIDER_LABEL):
            path = self.root / "Library/LaunchAgents" / (label + ".plist")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(plistlib.loads(path.read_bytes())["Label"], label)

    def test_default_installer_plan_has_no_write_or_launch_side_effect(self):
        gateway = self.root / "gateway"
        (gateway / "identity").mkdir(parents=True)
        (gateway / "terminal-manifest.json").write_text('{"site":"site-one"}')
        (gateway / "identity/node.json").write_text(json.dumps({"node": "a" * 64}))
        output = io.StringIO()
        with mock.patch.object(installer, "install") as install, contextlib.redirect_stdout(output):
            self.assertEqual(installer.main(["--repo", str(self.root / "repo"),
                                            "--state", str(self.root / "new-state"),
                                            "--gateway-state", str(gateway)]), 0)
        install.assert_not_called()
        self.assertFalse(json.loads(output.getvalue())["installed"])
        self.assertFalse((self.root / "new-state").exists())


if __name__ == "__main__":
    unittest.main()
