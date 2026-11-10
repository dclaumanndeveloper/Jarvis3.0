import subprocess
from threading import Event
from unittest.mock import patch

from jarvis_core.external_calendars import run_calendar_worker
from regression_helpers import OfflineCase


class CalendarWorkerTests(OfflineCase):
    def test_cancel_before_launch_starts_no_process(self):
        cancel = Event()
        cancel.set()
        with patch("jarvis_core.external_calendars.subprocess.Popen") as popen:
            with self.assertRaises(ValueError):
                run_calendar_worker({}, cancel)
            popen.assert_not_called()

    def test_cancellation_kills_waits_and_never_relaunches_process(self):
        cancel = Event()

        def blocked(*args, **kwargs):
            cancel.set()
            raise subprocess.TimeoutExpired("synthetic", 0.1)

        with patch("jarvis_core.external_calendars.subprocess.Popen") as popen:
            child = popen.return_value
            child.poll.return_value = None
            child.communicate.side_effect = blocked
            with self.assertRaises(ValueError):
                run_calendar_worker({"kind": "synthetic"}, cancel)
            self.assertEqual(popen.call_count, 1)
            child.kill.assert_called_once()
            child.wait.assert_called_once()

    def test_real_child_rejects_invalid_provider_without_network_or_token_echo(self):
        with self.assertRaises(ValueError) as caught:
            run_calendar_worker(
                {"provider": "invalid", "connection": {"access_token": "synthetic-secret"}}, Event()
            )
        self.assertNotIn("synthetic-secret", str(caught.exception))
