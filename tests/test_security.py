import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.main import AuthThrottle, _frame_sources
from app.store import Store


class AuthThrottleTests(unittest.TestCase):
    def test_blocks_after_limit_and_resets(self):
        throttle = AuthThrottle(limit=2, window=60)
        key = "127.0.0.1"
        self.assertEqual(throttle.retry_after(key), 0)
        throttle.fail(key)
        self.assertEqual(throttle.retry_after(key), 0)
        throttle.fail(key)
        self.assertGreater(throttle.retry_after(key), 0)
        throttle.reset(key)
        self.assertEqual(throttle.retry_after(key), 0)


class FrameSourceTests(unittest.TestCase):
    def test_local_drawio_origin_is_allowed(self):
        settings = Settings(drawio_url="http://localhost:8080")
        sources = _frame_sources(settings)
        self.assertIn("'self'", sources)
        self.assertIn("http://localhost:8080", sources)

    def test_cloud_drawio_allows_subdomains(self):
        settings = Settings(drawio_url="https://embed.diagrams.net")
        sources = _frame_sources(settings)
        self.assertIn("https://embed.diagrams.net", sources)
        self.assertIn("https://*.diagrams.net", sources)


class StoreTests(unittest.TestCase):
    def test_secret_values_are_encrypted_at_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp, secret_key="correct horse battery staple")
            try:
                store.set_secret_json("session", {"cookies": {"token": "super-secret"}})
                self.assertEqual(
                    store.get_secret_json("session"),
                    {"cookies": {"token": "super-secret"}},
                )
                raw = store.get("session") or b""
                self.assertNotIn(b"super-secret", raw)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
