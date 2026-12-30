"""CLI uses the demo profile only. No documents, Docker or network required."""

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

from scripts import demo
from scripts.slots import active, volumes


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.dir = self.root / "var/demo"
        self.dir.mkdir(parents=True)
        (self.dir / "password").touch()
        for name in (
            "order-42.xlsx",
            "receipt-8.xlsx",
            "invoice-a.pdf",
            "invoice-c.pdf",
        ):
            (self.root / name).write_bytes(name.encode("ascii"))

    def test_isolated_examples_use_actual_order_and_receipt_imports(self):
        for case, stock, filename in [
            ("A", False, "invoice-a.pdf"),
            ("B", False, "invoice-a.pdf"),
            ("C", False, "invoice-c.pdf"),
            ("D", True, "invoice-a.pdf"),
            ("E", True, "invoice-c.pdf"),
        ]:
            with self.subTest(case=case):
                replies = [
                    {"preview_id": "p1", "revision": 0},
                    {"order_id": "order", "version_id": "version"},
                ]
                if stock:
                    replies += [
                        {"preview_id": "p2", "revision": 1},
                        {"receipt_id": "lot"},
                    ]
                replies.append({"items": [{"invoice_id": "invoice"}]})
                post = Mock(side_effect=replies)
                order, item = demo.load_documents(case, self.root, post)
                calls = post.call_args_list
                self.assertEqual(order["version_id"], "version")
                self.assertEqual(item["invoice_id"], "invoice")
                self.assertEqual(calls[0].args, ("imports/orders/preview",))
                self.assertEqual(calls[1].args, ("imports/p1/commit", 0))
                self.assertEqual(
                    calls[1].kwargs["json"],
                    {
                        "mode": "three_way" if stock else "two_way",
                        "payment_basis": "on_receipt" if stock else "unknown",
                    },
                )
                self.assertEqual(len(calls), 5 if stock else 3)
                if stock:
                    self.assertEqual(calls[2].args, ("imports/receipts/preview",))
                    self.assertEqual(calls[2].kwargs["params"], {"order_id": "order"})
                    self.assertEqual(
                        calls[2].kwargs["files"]["file"][0], "receipt-8.xlsx"
                    )
                    self.assertEqual(calls[3].args, ("imports/p2/commit", 1))
                    self.assertEqual(calls[3].kwargs["json"], {"kind": "receipts"})
                self.assertEqual(calls[-1].args, ("invoices",))
                self.assertEqual(
                    calls[-1].kwargs["files"]["files[]"],
                    (filename, filename.encode("ascii"), "application/pdf"),
                )

    def test_profile_guard_runs_before_stopping_any_stack(self):
        httpx = MagicMock()
        httpx.Client.return_value.__enter__.return_value.get.return_value.json.return_value = {
            "profile": "local"
        }
        with (
            patch.dict(sys.modules, httpx=httpx),
            patch.object(demo, "stack") as stack,
            patch.object(demo, "DIR", self.dir),
            patch.object(demo, "ROOT", self.root),
        ):
            with self.assertRaises(RuntimeError):
                demo.switch("seed", "E", "original")
            stack.assert_not_called()
            self.assertEqual(active(self.root), ("original", {}))

    def test_switch_and_failed_seed_keep_previous_set_without_replaying_b(self):
        httpx = MagicMock()
        httpx.Client.return_value.__enter__.return_value.get.return_value.json.return_value = {
            "profile": "demo"
        }
        sets = {}
        output = io.StringIO()
        with (
            patch.dict(sys.modules, httpx=httpx),
            patch.object(demo, "DIR", self.dir),
            patch.object(demo, "ROOT", self.root),
            patch.object(demo, "examples", return_value=self.root),
            patch.object(demo, "stack") as stack,
            patch.object(demo, "seed") as seed,
            redirect_stdout(output),
            redirect_stderr(io.StringIO()),
        ):
            for case in ("B", "C", "E"):
                demo.switch("seed", case, "original")
                slot, state = active(self.root)
                sets[case] = slot
                self.assertEqual(state["case"], case)
                self.assertEqual("replay" in state, case == "B")
            self.assertNotEqual(
                volumes("doclens_demo", sets["C"]), volumes("doclens_demo", sets["E"])
            )
            demo.switch("use", "A", sets["C"])
            self.assertEqual(active(self.root)[0], sets["C"])
            seed.side_effect = RuntimeError("failed")
            with self.assertRaises(RuntimeError):
                demo.switch("seed", "D", "original")
            self.assertEqual(active(self.root)[0], sets["C"])
            self.assertTrue(
                all(
                    c.args[0] in {"down", "up"} and c.args[1] == "demo"
                    for c in stack.call_args_list
                )
            )
            output.seek(0)
            output.truncate(0)
            demo.switch("list", "A", "original")
            self.assertIn("* " + sets["C"] + " · C", output.getvalue())
            self.assertIn(sets["E"] + " · E", output.getvalue())
            self.assertNotIn(
                json.loads((self.dir / (sets["B"] + ".json")).read_text())["replay"],
                output.getvalue(),
            )
