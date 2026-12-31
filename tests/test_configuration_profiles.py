import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from biomerte.configuration_client import ConfigurationError
from biomerte.configuration_profiles import load_service_config, main, profile_entries


class ConfigurationProfileTests(unittest.TestCase):
    def test_existing_portable_configs_round_trip_and_extensions_are_private(self):
        portable = Path(__file__).resolve().parents[1] / "deploy/portable-services"
        for service, fixture in (("stream-router", "router"), ("rover", "rover")):
            with self.subTest(service=service):
                config = json.loads((portable / (fixture + ".example.json")).read_text())
                config["new_backend"] = {"header": "private extension"}
                settings, credentials = profile_entries(service, config)
                self.assertEqual(settings["visibility"], "public")
                self.assertEqual(credentials["visibility"], "protected")
                expected_private = {"new_backend"}
                if service == "stream-router":
                    expected_private.update(("service_authority_secret", "remote_controllers"))
                self.assertEqual(set(credentials["value"]), expected_private)
                self.assertEqual({**settings["value"], **credentials["value"]}, config)
        config = {"camera_light": {"url": "https://x/api/light?auth=private", "device_id": "a"},
                  "gateway": "https://secret@host", "channels": {"forward": 1, "other": "private"}}
        self.assertEqual(profile_entries("rover", config)[0]["value"], {})

    def test_import_and_startup_preserve_projection_with_no_credentials_in_output(self):
        config = {"control_ntp": True, "owner_bridge_controllers": {"authority": {"secret": "private value"}}}
        with tempfile.TemporaryDirectory() as tmp, patch("biomerte.configuration_profiles.ConfigurationClient") as client:
            path = Path(tmp) / "router.json"
            path.write_text(json.dumps(config))
            self.assertEqual(load_service_config(path, "stream-router"), config)
            client.assert_not_called()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main(["import", "stream-router", str(path), "--key-file", "/writer", "--url", "https://config"])
            self.assertNotIn("private value", out.getvalue())
            entries = profile_entries("stream-router", config)
            client.return_value.put_many.assert_called_once_with("stream-router", entries, create_only=True)
            bootstrap = {"configuration_service": {"url": "https://config", "key_file": "/reader"}}
            path.write_text(json.dumps(bootstrap))
            client.return_value.get_many.return_value = {"entries": list(reversed(entries))}
            self.assertEqual(load_service_config(path, "stream-router"), config)
            client.return_value.get_many.assert_called_once_with("stream-router", ["settings", "credentials"])
            client.return_value.get_many.side_effect = ConfigurationError("Access denied", 404)
            with self.assertRaises(ConfigurationError):
                load_service_config(path, "stream-router")
            path.write_text(json.dumps({**bootstrap, **config}))
            with self.assertRaises(ConfigurationError):
                load_service_config(path, "stream-router")

    def test_malformed_or_partially_public_profiles_cannot_start(self):
        with tempfile.TemporaryDirectory() as tmp, patch("biomerte.configuration_profiles.ConfigurationClient") as client:
            path = Path(tmp) / "bootstrap"
            path.write_text(json.dumps({"configuration_service": {"url": "https://config", "key_file": "/reader"}}))
            settings, credentials = profile_entries("rover", {"channels": {"forward": 1}})
            for entries in ([settings], [settings, {**credentials, "visibility": "public"}],
                            [settings, {**credentials, "value": settings["value"]}]):
                client.return_value.get_many.return_value = {"entries": entries}
                with self.assertRaises(ConfigurationError):
                    load_service_config(path, "rover")


if __name__ == "__main__":
    unittest.main()
