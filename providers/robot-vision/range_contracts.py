"""Agent-facing range world and navigation contract declarations."""
import json
from pathlib import Path

SESSION = {"session_id": "str", "generation": "int"}
RANGE_SPECS = json.loads(Path(__file__).with_name("range-contracts.json").read_text())
RANGE_OPERATIONS = [name for name, _, _ in RANGE_SPECS]
