import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".agents" / "skills" / "econ-design" / "scripts"
EX = ROOT / "examples"
sys.path.insert(0, str(SCRIPT))
import catalog as c  # noqa: E402
import econ  # noqa: E402
import evidence as e  # noqa: E402
import sources as s  # noqa: E402


class TestDesign(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.db = c.connect(self.folder / "test.db")
        self.addCleanup(self.db.close)

    def attach(self):
        return e.attach(self.db, EX / "study.txt", title="模拟研究 A", year=2020)

    def test_metadata_doi(self):
        p = c.ingest(
            self.db, "els", dict(title="A paper", doi="https://doi.org/10.1234/AbC")
        )
        q = c.ingest(
            self.db, "other", dict(title="A changed title", doi="doi:10.1234/abc")
        )
        self.assertEqual(p, q)
        self.assertEqual(len(c.find(self.db)[0]["sources"]), 2)
        self.assertEqual(e.stats(self.db)["hits"], {})

    def test_conflicts(self):
        base = dict(title="A paper", year=2022)
        a = c.ingest(self.db, "els", dict(**base, doi="10.1234/a"))
        b = c.ingest(self.db, "other", dict(**base, doi="10.1234/b"))
        self.assertNotEqual(a, b)
        self.assertNotEqual(
            a, c.ingest(self.db, "other", dict(**base, ref="ambiguous"))
        )

    def test_adapters(self):
        a = s.import_rows(self.db, "zotero", s.read_records(EX / "refs.json"))
        b = s.import_rows(
            self.db,
            "undermind",
            {"result": "[Ex20] 模拟研究 A (2020)\nBy Example\nFull text X"},
            "test",
        )
        self.assertEqual(a, b)
        self.assertEqual(self.attach()["paper"], a[0])
        self.assertEqual(len(c.find(self.db, "模拟研究")), 1)

    def test_scope(self):
        for workspace in ("one", "two"):
            s.import_rows(self.db, "undermind", f"[Ex20] {workspace} (2020)", workspace)
        self.assertEqual(len(c.find(self.db)), 2)

    def test_edges(self):
        for a, b, n in (("R&D", "bank borrowing", 1), ("R&D", "bank borrowing", 0)):
            r = s.claims(self.db, EX / "edges.csv", a, b, 4)
            self.assertEqual(r["new_edges"], n)
        self.assertEqual(len(c.find(self.db, x="R&D", y="bank borrowing")), 1)
        self.assertEqual(c.find(self.db, x="bank borrowing", y="R&D"), [])
        self.assertFalse(c.concept("unemployment", "employment"))
        self.assertTrue(c.concept("youth employment", "employment"))
        self.assertFalse(c.concept("credit", "it"))

    def test_online_cache(self):
        with patch.object(
            s, "get", return_value=b'{"results":[{"title":"Test"}]}'
        ) as get:
            self.assertFalse(s.online(self.db, "els", "term")["cached"])
            self.assertTrue(s.online(self.db, "els", "term")["cached"])
            self.assertEqual(get.call_count, 1)
        with patch.object(
            s,
            "get",
            return_value=b'[{"key":"AAA","data":{"title":"ABC","date":"2007"}}]',
        ):
            self.assertEqual(len(s.online(self.db, "zotero", "term")["ids"]), 1)

    def test_original(self):
        r = self.attach()
        self.assertEqual(r["pages"], 2)
        self.assertTrue(self.attach()["reused"])
        self.assertEqual(
            set(k for k, v in e.stats(self.db)["papers_with_leads"].items() if v),
            set(e.RULES),
        )
        for row in e.rows(self.db):
            e.check(self.db, row["id"])
        self.assertEqual(e.stats(self.db)["papers_confirmed"]["identification"], 0)

    def test_pack(self):
        self.attach()
        for budget in (2, 120, 400, 900, 3200):
            arr = e.pack(self.db, budget, 2, status="pending")
            self.assertLessEqual(len(c.dump(arr)), budget)
            self.assertEqual(len({(r["page"], r["quote"]) for r in arr}), len(arr))

    def test_manual(self):
        self.attach()
        with self.assertRaises(ValueError):
            e.mark(self.db, 1, 1, "model", "a sentence not on page one")
        hit = e.mark(self.db, 1, 2, "model", "表 2")
        self.assertEqual(e.check(self.db, hit)["quote"], "表 2")

    def test_review(self):
        self.attach()
        batch = s.read_records(EX / "review.json")
        with self.assertRaises(ValueError):
            e.review(self.db, batch, "llm:example")
        e.review(self.db, batch, "researcher")
        e.review(self.db, batch, "researcher")
        self.assertEqual(
            e.stats(self.db)["confirmed_labels"],
            [["definition", "RD/beginning_assets", 1]],
        )
        self.assertNotIn(
            1, [r["hit"] for r in e.pack(self.db, 3200, 5, status="pending")]
        )
        self.assertEqual(len(list(e.rows(self.db, status="confirmed"))), 1)

    def test_rollback(self):
        self.attach()
        self.db.commit()
        batch = s.read_records(EX / "review.json")
        with self.assertRaises(ValueError), self.db:
            e.review(self.db, batch + [dict(batch[0], quote="altered")], "researcher")
        self.assertEqual(len(list(e.rows(self.db, status="confirmed"))), 0)

    def test_cli(self):
        def cli(*args):
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT / "econ.py"),
                    "--db",
                    str(self.folder / "cli.db"),
                    *args,
                ],
                cwd=self.folder,
                capture_output=True,
                env={**os.environ, "PYTHONUTF8": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        cli("import", "zotero", str(EX / "refs.json"))
        cli("attach", str(EX / "study.txt"), "--paper", "1")
        self.assertEqual(cli("show", "1")["sources"][0]["source"], "zotero")
        self.assertTrue(cli("scan", "DemoPanel"))
        self.assertTrue(
            cli("audit", "1", "--file", str(EX / "study.txt"))["file_checked"]
        )
        cli("review", str(EX / "review.json"), "--by", "demo")
        self.assertEqual(cli("export", "results.csv")["rows"], 1)
        self.assertIn(
            "期初总资产", (self.folder / "results.csv").read_text(encoding="utf-8-sig")
        )
        self.assertTrue(cli("export", "out.jsonl", "--status", "all")["rows"] > 1)

    def test_batch_and_matrix(self):
        manifest = self.folder / "papers.csv"
        (self.folder / "paper.txt").write_bytes((EX / "study.txt").read_bytes())
        manifest.write_text(
            "path,title,year,doi\npaper.txt,Study,2020,\n", encoding="utf-8"
        )
        self.assertEqual(econ.batch(self.db, manifest)["files"], 1)
        self.assertEqual(econ.batch(self.db, manifest)["reused"], 1)
        e.review(self.db, s.read_records(EX / "review.json"), "demo")
        out = self.folder / "matrix.csv"
        econ.matrix(self.db, out)
        self.assertIn("[confirmed, p.1, #1]", out.read_text(encoding="utf-8-sig"))
        self.assertIn("unverified", out.read_text(encoding="utf-8-sig"))
        with self.assertRaises(FileExistsError):
            econ.matrix(self.db, out)

    def test_invalid_path(self):
        manifest = self.folder / "outside.csv"
        manifest.write_text("path,title\n../outside.txt,Test\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            econ.batch(self.db, manifest)

    def test_cues(self):
        self.assertEqual(e.cues("formula", "X = Y / Z.")["lhs"], "X")
        self.assertIn(
            "DiD", e.cues("identification", "Difference-in-differences")["mentions"]
        )

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "optional pyarrow")
    def test_parquet(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        p = self.folder / "demo.parquet"
        pq.write_table(
            pa.Table.from_pylist(
                [
                    dict(
                        paper_id="wtest",
                        title="Title",
                        year=2021.0,
                        cause="Bank credit",
                        effect="R&D",
                        edge_overlap=5,
                    )
                ]
            ),
            p,
        )
        self.assertEqual(s.claims(self.db, p, "credit", "R&D", 4)["matched"], 1)

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "optional pypdf")
    def test_scan_warning(self):
        from pypdf import PdfWriter

        f = self.folder / "blank.pdf"
        writer = PdfWriter()
        writer.add_blank_page(220, 300)
        writer.write(str(f))
        with self.assertRaisesRegex(ValueError, "OCR"):
            e.attach(self.db, f, title="Scanned")


if __name__ == "__main__":
    unittest.main()
