import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock

from biomerte.configuration_client import ConfigurationError


source = Path(__file__).resolve().parents[1] / "seed_configuration.py"
spec = importlib.util.spec_from_file_location("seed_configuration", source)
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


class PolicySeed(unittest.TestCase):
    def test_rerunning_preserves_an_existing_tuned_value(self):
        writer, reader = Mock(), Mock()
        defaults = [{"namespace": "assistant.idle_wait", "key": "backlog_check_seconds", "value": 3600}]
        writer.put.side_effect = ConfigurationError("Already exists", 412)
        reader.get.return_value = {"visibility": "public", "value": 300}
        result = seed.seed_defaults(reader, writer, defaults)
        writer.put.assert_called_once_with("assistant.idle_wait", "backlog_check_seconds", 3600,
                                           visibility="public", create_only=True)
        self.assertEqual(result[0]["status"], "existing")
        reader.get.side_effect = ConfigurationError("Not found", 404)
        with self.assertRaisesRegex(ConfigurationError, "unavailable to public readers"):
            seed.seed_defaults(reader, writer, defaults)
