from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus


class CapabilityRegistryTests(unittest.TestCase):
    def test_optional_capability_starts_disabled(self):
        registry = CapabilityRegistry(["voice"])

        self.assertEqual(registry.status("voice").state, CapabilityState.DISABLED)

    def test_can_publish_degraded_state_without_failing_registry(self):
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("local_ai", CapabilityState.DEGRADED, "Modelo ausente."))

        self.assertEqual(registry.status("local_ai").detail, "Modelo ausente.")

    def test_rejects_unsafe_capability_names(self):
        with self.assertRaises(ValueError):
            CapabilityRegistry().publish(CapabilityStatus("local-ai", CapabilityState.READY))
