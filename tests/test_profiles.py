import unittest

from scripts import dev
from scripts.slots import volumes


class IsolationTests(unittest.TestCase):
    def test_test_cleanup_needs_owned_run(self):
        for profile in ("demo", "local", "test"):
            with self.assertRaises(SystemExit):
                dev.stack("discard-test", profile, "aaaaaaaaaaaa")

    def test_only_demo_may_switch_slots(self):
        self.assertEqual(
            volumes("doclens_demo", "original"),
            ("doclens_demo_database", "doclens_demo_documents"),
        )
        self.assertEqual(
            volumes("doclens_demo", "a123456789ab"),
            (
                "doclens_demo_a123456789ab_database",
                "doclens_demo_a123456789ab_documents",
            ),
        )
        for project, slot in [
            ("doclens_local", "a123456789ab"),
            ("doclens_demo", "../local"),
            ("doclens_demo", "local"),
            ("other", "original"),
        ]:
            with self.assertRaises(ValueError):
                volumes(project, slot)

    def test_reject_bad_command_before_docker(self):
        for profile in ("local", "demo", "test"):
            with self.assertRaises(SystemExit):
                dev.stack("anything", profile, "fdebac123000")
