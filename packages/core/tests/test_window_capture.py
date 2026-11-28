"""Phase 10: one frame of the window in front, chosen automatically (Windows adapter faked)."""

import base64
import json
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.vision_png import MAX_BYTES, validate_png
from jarvis_core.window_capture import (
    WindowCapture,
    WindowCaptureError,
    WindowsScreen,
    canonical_png,
)
from regression_helpers import OfflineCase


def bgra(width, height, color=(10, 200, 30)):
    return bytes([color[2], color[1], color[0], 255]) * (width * height)


class FakeScreen:
    def __init__(self, front=(1, 4242, False), size=(1600, 900), app="Code.exe", noisy=False):
        self.front, self.size, self.app, self.noisy, self.reads = front, size, app, noisy, 0

    def foreground(self):
        return self.front

    def app_name(self):
        return self.app

    def pixels(self, window):
        self.reads += 1
        width, height = self.size
        if self.noisy:
            import random

            rng = random.Random(7)
            return width, height, bytes(rng.randint(0, 255) for _ in range(width * height * 4))
        return width, height, bgra(width, height)


class CanonicalTests(OfflineCase):
    def test_frames_are_reduced_to_the_validated_panel_png(self):
        frame = canonical_png(1600, 900, bgra(1600, 900))
        self.assertEqual((frame["width"], frame["height"]), (768, 432))
        validate_png(frame["png"])
        data = base64.b64decode(frame["png"])
        self.assertLessEqual(len(data), MAX_BYTES)
        small = canonical_png(10, 5, bgra(10, 5))
        self.assertEqual((small["width"], small["height"]), (10, 5))

    def test_noisy_frames_shrink_until_they_fit(self):
        screen = FakeScreen(size=(900, 900), noisy=True)
        frame = canonical_png(*screen.pixels(1))
        self.assertLess(frame["width"], 768)
        self.assertLessEqual(len(base64.b64decode(frame["png"])), MAX_BYTES)

    def test_bad_sizes_and_buffers_are_refused(self):
        for width, height, data in (
            (0, 1, b""),
            (9000, 1, b""),
            (5000, 5000, b""),
            (2, 2, b"\x00" * 3),
        ):
            with self.assertRaises(WindowCaptureError):
                canonical_png(width, height, data)


class CaptureTests(OfflineCase):
    def test_the_window_in_front_is_read_once_and_only_its_app_name_is_returned(self):
        screen = FakeScreen()
        result = WindowCapture(lambda: screen, own=lambda: {1, 2}).capture()
        self.assertEqual(screen.reads, 1)
        self.assertEqual(result["app"], "Code.exe")
        self.assertEqual(set(result), {"png", "width", "height", "app", "note"})
        self.assertIn("título da janela não foi lido", result["note"])

    def test_the_jarvis_window_no_window_and_minimised_windows_are_refused_without_reading(self):
        cases = (
            (FakeScreen(front=(1, 2, False)), "janela do Jarvis"),
            (FakeScreen(front=None), "Nenhuma janela"),
            (FakeScreen(front=(1, 9, True)), "minimizada"),
        )
        for screen, message in cases:
            with self.assertRaisesRegex(WindowCaptureError, message):
                WindowCapture(lambda screen=screen: screen, own=lambda: {1, 2}).capture()
            self.assertEqual(screen.reads, 0)

    def test_an_unusual_app_name_is_dropped(self):
        result = WindowCapture(lambda: FakeScreen(app="x" * 200), own=set).capture()
        self.assertIsNone(result["app"])

    def test_the_real_adapter_exists_only_on_windows(self):
        if sys.platform == "win32":
            self.skipTest("Windows host")
        with self.assertRaisesRegex(WindowCaptureError, "só existe no Windows"):
            WindowsScreen()
        self.assertFalse(WindowCapture().available())


class WindowCaptureAPITests(OfflineCase):
    allow_loopback = True

    def test_off_windows_the_route_explains_and_captures_nothing(self):
        registry = CapabilityRegistry()
        server = LocalApiServer(CoreRuntime(registry), registry, window_capture=WindowCapture())
        server.start()
        self.addCleanup(server.stop)
        request = Request(
            server.url + "/v1/vision/window-capture",
            data=b"{}",
            headers={"Authorization": "Bearer " + server.token, "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=3) as response:
                status, payload = response.status, json.load(response)
        except HTTPError as error:
            with error:
                status, payload = error.code, json.load(error)
        if sys.platform == "win32":
            self.skipTest("Windows host")
        self.assertEqual(status, 503)
        self.assertIn("só existe no Windows", payload["message"])
