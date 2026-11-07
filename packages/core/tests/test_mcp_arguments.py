import subprocess
from unittest.mock import patch

from regression_helpers import OfflineCase
from jarvis_core.mcp_arguments import validate_arguments


class MCPArgumentRegressionTests(OfflineCase):
    def test_isolated_validator_accepts_matching_arguments(self):
        validate_arguments(
            {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]},
            {"count": 2},
        )

    def test_wrong_types_unknown_draft_and_remote_references_are_rejected(self):
        cases = [
            (
                {"type": "object", "properties": {"count": {"type": "integer"}}},
                {"count": "secret fictício"},
            ),
            ({"$schema": "https://invalid.example/draft", "type": "object"}, {}),
            ({"$ref": "http://127.0.0.1:1/schema"}, {}),
            ({"$ref": "file:///untrusted/schema.json"}, {}),
        ]
        for schema, arguments in cases:
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                validate_arguments(schema, arguments)

    def test_oversized_arguments_never_start_a_validation_process(self):
        with patch("jarvis_core.mcp_arguments.subprocess.run") as process:
            with self.assertRaises(ValueError):
                validate_arguments({}, {"text": "x" * 32001})
            process.assert_not_called()

    def test_timeout_is_reported_without_exposing_arguments(self):
        with patch(
            "jarvis_core.mcp_arguments.subprocess.run",
            side_effect=subprocess.TimeoutExpired("validator", 5),
        ):
            with self.assertRaises(ValueError) as error:
                validate_arguments({}, {"secret": "do-not-log"})
        self.assertNotIn("do-not-log", str(error.exception))
