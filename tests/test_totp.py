import base64
import unittest
from unittest.mock import patch

from app import totp

# RFC 6238 test secret: the ASCII string "12345678901234567890".
SECRET = base64.b32encode(b"12345678901234567890").decode()


class NormaliseTests(unittest.TestCase):
    def test_strips_authenticator_spacing(self):
        self.assertEqual(totp.normalise("123 456"), "123456")
        self.assertEqual(totp.normalise(" 123 456 "), "123456")
        self.assertEqual(totp.normalise("123-456"), "123456")

    def test_keeps_only_ascii_digits(self):
        self.assertEqual(totp.normalise("12a34b56"), "123456")
        self.assertEqual(totp.normalise("code: 123 456"), "123456")
        self.assertEqual(totp.normalise("١٢٣٤٥٦"), "")

    def test_empty_input(self):
        self.assertEqual(totp.normalise(""), "")
        self.assertEqual(totp.normalise(None), "")


class TotpNowTests(unittest.TestCase):
    def test_rfc6238_vector(self):
        with patch("app.totp.time.time", return_value=59):
            self.assertEqual(totp.totp_now(SECRET, digits=8), "94287082")
            self.assertEqual(totp.totp_now(SECRET), "287082")

    def test_secret_spacing_and_case_are_ignored(self):
        spaced = " ".join(SECRET[i : i + 4] for i in range(0, len(SECRET), 4)).lower()
        with patch("app.totp.time.time", return_value=59):
            self.assertEqual(totp.totp_now(spaced), "287082")

    def test_empty_secret(self):
        self.assertEqual(totp.totp_now(""), "")


if __name__ == "__main__":
    unittest.main()
