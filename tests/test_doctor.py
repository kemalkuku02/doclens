import unittest
from unittest.mock import patch

from scripts import dev


class DoctorTests(unittest.TestCase):
    @patch("scripts.dev.shutil.which", return_value=None)
    def test_missing_docker(self, _):
        with patch("pathlib.Path.mkdir", side_effect=AssertionError):
            checks = {c.name: c for c in dev.doctor()}
        self.assertFalse(checks["Docker"].ok)
        self.assertIn("не найден", checks["Docker"].detail)
        self.assertTrue(
            {"8170", "8171", "OCR", "CPU", "Python", "Диск"} <= checks.keys()
        )

    def test_occupied(self):
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            self.assertFalse(dev.port(sock.getsockname()[1]).ok)
