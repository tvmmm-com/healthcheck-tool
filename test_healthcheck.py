import itertools
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from healthcheck import backoff_delays, http_ok, port_alive, run_restart, watch


class TestBackoff(unittest.TestCase):
    def test_grows_and_caps(self):
        vals = list(itertools.islice(backoff_delays(5, 300), 8))
        self.assertEqual(vals, [5, 10, 20, 40, 80, 160, 300, 300])

    def test_custom_factor(self):
        vals = list(itertools.islice(backoff_delays(1, 100, factor=3), 4))
        self.assertEqual(vals, [1, 3, 9, 27])

    def test_rejects_bad_args(self):
        with self.assertRaises(ValueError):
            next(backoff_delays(0, 300))


class TestPortAlive(unittest.TestCase):
    def test_open_and_closed(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        self.assertTrue(port_alive("127.0.0.1", port))
        srv.close()
        self.assertFalse(port_alive("127.0.0.1", port, timeout=0.5))


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

    def log_message(self, *args):
        pass


class TestHttpOk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_ok_and_not_found(self):
        self.assertTrue(http_ok(f"http://127.0.0.1:{self.port}/health"))
        self.assertFalse(http_ok(f"http://127.0.0.1:{self.port}/missing"))

    def test_unreachable(self):
        self.assertFalse(http_ok("http://127.0.0.1:1/health", timeout=1))


class TestWatch(unittest.TestCase):
    def run_watch(self, outcomes, **kwargs):
        results = iter(outcomes)
        sleeps = []
        restarts = []
        rc = watch(lambda: next(results), sleep=sleeps.append,
                   restart=lambda: restarts.append(1) or True, **kwargs)
        return rc, sleeps, restarts

    def test_healthy_uses_interval(self):
        rc, sleeps, restarts = self.run_watch(
            [True, True, True], interval=60, max_checks=3)
        self.assertEqual(rc, 0)
        self.assertEqual(sleeps, [60, 60])
        self.assertEqual(restarts, [])

    def test_failures_backoff_and_give_up(self):
        rc, sleeps, _ = self.run_watch(
            [False] * 4, max_failures=4, base_delay=5, cap_delay=300)
        self.assertEqual(rc, 1)
        self.assertEqual(sleeps, [5, 10, 20])

    def test_restart_every_n_failures(self):
        rc, _, restarts = self.run_watch(
            [False] * 7, max_failures=7, restart_after=3)
        self.assertEqual(rc, 1)
        self.assertEqual(len(restarts), 2)  # at failure 3 and 6

    def test_recovery_resets_backoff(self):
        rc, sleeps, _ = self.run_watch(
            [False, False, True, False, True],
            interval=60, max_checks=5, base_delay=5)
        self.assertEqual(rc, 0)
        self.assertEqual(sleeps, [5, 10, 60, 5])

    def test_no_restart_without_hook(self):
        sleeps = []
        rc = watch(lambda: False, sleep=sleeps.append, max_failures=2)
        self.assertEqual(rc, 1)


class TestRunRestart(unittest.TestCase):
    def test_success_and_failure(self):
        self.assertTrue(run_restart("true"))
        self.assertFalse(run_restart("false"))


if __name__ == "__main__":
    unittest.main()
