"""Offline fixtures: only temporary project data and explicit fake adapters."""

from copy import deepcopy
from pathlib import Path
import sys
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.turns import ActionProposal


def proposal(capability, action, parameters=None):
    return ActionProposal(capability, action, parameters or {}, "Revisão de teste")


class OfflineCase(unittest.TestCase):
    allow_loopback = False

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        original_connect = socket.socket.connect

        def connect(stream, address):
            if self.allow_loopback and isinstance(address, tuple) and address[0] == "127.0.0.1":
                return original_connect(stream, address)
            raise AssertionError("Network forbidden in offline regression")

        guard = patch("socket.socket.connect", connect)
        guard.start()
        self.addCleanup(guard.stop)

    def join(self, service):
        self.assertIsNotNone(service._thread)
        service._thread.join(5)
        self.assertFalse(service._thread.is_alive(), "Worker must settle within five seconds")


class FakeMCP:
    busy = False

    def __init__(self):
        self.binding = {"configuration": "a", "executable": "b", "schema": "c"}
        self.schema = {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        }
        self.cancelled = []
        self.prepared = []

    def read(self):
        return {
            "catalog": {
                "demo": {"tools": [{"name": "echo", "description": "Apenas dados de teste"}]}
            }
        }

    def definition(self, server, tool):
        if (server, tool) != ("demo", "echo"):
            raise ValueError("Tool not selected")
        return deepcopy(self.binding), deepcopy(self.schema)

    def prepare_call(self, server, tool, arguments, reference):
        self.prepared.append((server, tool, arguments, reference))
        return {"binding": deepcopy(self.binding), "reference": reference}

    def cancel_call(self, identifier):
        self.cancelled.append(identifier)
