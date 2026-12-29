import unittest

from scripts.release_inventory import check_file, dependencies, summarize


class InventoryTests(unittest.TestCase):
    def test_only_known_synthetic_media_may_be_packaged(self):
        for name in (
            "out/secret.key",
            "var/profile/password",
            "samples/bill.pdf",
            "docs/copy.XLSX",
            "backend/.env",
            "docs/image.png",
            "some/path/.env.local",
            "fixtures/db.dump",
            "backend/original.bin",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                check_file(name, b"")
        for value in (b"ghp_" + b"A" * 36, b"-----BEGIN " + b"PRIVATE KEY-----"):
            with self.assertRaises(ValueError) as err:
                check_file("scripts/setup.py", value)
            self.assertNotIn(value.decode(), str(err.exception))
        check_file("fixtures/cases.json", b"[]")
        check_file("docs/quality/screens/review-1024-100.png", b"\x00")
        check_file(".env.example", b"NO_CREDENTIALS=true")

    def test_refuse_incomplete_lock_or_misleading_clean_report(self):
        with self.assertRaises(ValueError):
            dependencies({"name": "missing", "version": "1"}, "npm")
        py = {
            "summary": {
                "audited_packages": 1,
                "vulnerabilities": 1,
                "adverse_statuses": 0,
            },
            "vulnerabilities": [],
        }
        npm = {
            "metadata": {"dependencies": {"total": 1}, "vulnerabilities": {"total": 0}},
            "vulnerabilities": {},
        }
        with self.assertRaises(ValueError):
            summarize(py, npm, 1, 1)
        py["summary"]["vulnerabilities"] = 0
        with self.assertRaises(ValueError):
            summarize(py, npm, 2, 1)
        self.assertEqual(summarize(py, npm, 1, 1)["python"], [])
