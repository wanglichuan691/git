import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from ai_service.model import access, state


class ModelAccessTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(state, "DB", Path(folder) / "chat.sqlite3"))
        self.code = sha256(b"test-code-for-unit-tests").digest()
        self.next_code = sha256(b"new-test-code-for-unit-tests").digest()

    def test_grants_are_scoped_to_an_account_and_active_code(self):
        self.assertFalse(access.has_grant(5, self.code))
        self.assertEqual(access.redeem(5, self.code, self.code), "enabled")
        self.assertTrue(access.has_grant(5, self.code))
        self.assertFalse(access.has_grant(6, self.code))
        self.assertFalse(access.has_grant(5, self.next_code))
        self.assertEqual(access.redeem(5, self.next_code, self.next_code), "enabled")
        self.assertTrue(access.has_grant(5, self.next_code))
        self.assertFalse(access.has_grant(5, self.code))

    def test_parallel_failures_are_limited_and_expire(self):
        def wrong_attempt(_):
            return access.redeem(5, self.next_code, self.code)

        with patch.object(access.time, "time", return_value=1000):
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(wrong_attempt, range(8)))
            self.assertEqual(results.count("invalid"), 5)
            self.assertEqual(results.count("limited"), 3)
            self.assertEqual(access.redeem(5, self.code, self.code), "limited")
            self.assertFalse(access.has_grant(5, self.code))
            self.assertEqual(access.redeem(6, self.code, self.code), "enabled")

        with patch.object(access.time, "time", return_value=1901):
            self.assertEqual(access.redeem(5, self.code, self.code), "enabled")
            self.assertTrue(access.has_grant(5, self.code))


if __name__ == "__main__":
    unittest.main()
