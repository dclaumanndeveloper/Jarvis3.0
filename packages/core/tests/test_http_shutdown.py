"""Regression for early HTTP rejection while a request body is still in flight."""
import socket
from http.client import HTTPConnection, HTTPResponse
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlparse

from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer, _LocalHTTPServer
from jarvis_core.runtime import CoreRuntime


class HTTPShutdownTests(TestCase):
    def server(self):
        # No bind/runtime is needed to exercise TCP teardown deterministically.
        return object.__new__(_LocalHTTPServer)

    def test_shutdown_drains_unread_body_after_write_half_close(self):
        connection = Mock()
        connection.recv.side_effect = [b"unparsed request body", b""]
        self.server().shutdown_request(connection)
        connection.shutdown.assert_called_once_with(socket.SHUT_WR)
        self.assertEqual(connection.recv.call_count, 2)
        connection.close.assert_called_once()
        names = [call[0] for call in connection.mock_calls]
        self.assertLess(names.index("shutdown"), names.index("recv"))
        self.assertLess(names.index("recv"), names.index("close"))

    def test_peer_that_keeps_sending_is_bounded_by_bytes(self):
        connection = Mock()
        connection.recv.side_effect = lambda size: b"x" * size
        with patch("jarvis_core.local_api.time.monotonic", return_value=0):
            self.server().shutdown_request(connection)
        self.assertGreater(connection.recv.call_count, 0)
        self.assertLessEqual(sum(call.args[0] for call in connection.recv.call_args_list), 1024 * 1024)
        connection.close.assert_called_once()

    def test_total_drain_deadline_does_not_reset_per_chunk(self):
        connection = Mock()
        connection.recv.return_value = b"x"
        with patch("jarvis_core.local_api.time.monotonic", side_effect=[10, 10.01, 10.3]):
            self.server().shutdown_request(connection)
        self.assertEqual(connection.recv.call_count, 1)
        self.assertLessEqual(connection.settimeout.call_args.args[0], .25)
        connection.close.assert_called_once()

    def test_timeout_or_disconnected_peer_always_closes(self):
        for failure in (TimeoutError(), ConnectionResetError()):
            with self.subTest(failure=type(failure).__name__):
                connection = Mock()
                connection.recv.side_effect = failure
                self.server().shutdown_request(connection)
                connection.close.assert_called_once()

    def test_already_disconnected_socket_is_closed_without_reading(self):
        connection = Mock()
        connection.shutdown.side_effect = OSError("disconnected")
        self.server().shutdown_request(connection)
        connection.recv.assert_not_called()
        connection.close.assert_called_once()

    def test_repeated_unauthorized_posts_keep_the_401_response(self):
        registry = CapabilityRegistry()
        runtime = CoreRuntime(registry)
        runtime.process_turn = Mock(side_effect=AssertionError("unauthorized execution"))
        server = LocalApiServer(runtime, registry)
        server.start()
        self.addCleanup(server.stop)
        url = urlparse(server.url)
        for index in range(32):
            with self.subTest(request=index):
                connection = HTTPConnection(url.hostname, url.port, timeout=3)
                try:
                    connection.request("POST", "/v1/turns", body=b"x" * (1 + index * 2048),
                                       headers={"Authorization": "Bearer wrong"})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 401)
                    self.assertEqual(response.read(), b'{"error":"unauthorized"}')
                finally:
                    connection.close()
        runtime.process_turn.assert_not_called()

    def test_401_is_received_before_delayed_body_without_reset_or_effect(self):
        registry = CapabilityRegistry()
        runtime = CoreRuntime(registry)
        runtime.process_turn = Mock(side_effect=AssertionError("unauthorized execution"))
        server = LocalApiServer(runtime, registry)
        server.start()
        self.addCleanup(server.stop)
        url = urlparse(server.url)
        with socket.create_connection((url.hostname, url.port), timeout=2) as connection:
            connection.sendall(
                b"POST /v1/turns HTTP/1.0\r\nAuthorization: Bearer wrong\r\n"
                b"Content-Type: application/json\r\nContent-Length: 4096\r\n\r\n"
            )
            response = HTTPResponse(connection)
            response.begin()
            self.assertEqual(response.status, 401)
            self.assertEqual(response.read(), b'{"error":"unauthorized"}')
            response.close()
            # Reproduce a client sending its body just after the early 401.
            connection.sendall(b"x" * 4096)
            connection.shutdown(socket.SHUT_WR)
            self.assertEqual(connection.recv(1), b"")
        runtime.process_turn.assert_not_called()
