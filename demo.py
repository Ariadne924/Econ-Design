"""Run the synthetic example offline with a fresh, isolated catalog."""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "econ-design" / "scripts"))
import catalog  # noqa: E402
import econ  # noqa: E402
import evidence  # noqa: E402
import sources  # noqa: E402


def main():
    demo = ROOT / "examples"
    out = ROOT / ".econ-design"
    out.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=out, prefix="demo-"))
    db = catalog.connect(folder / "demo.sqlite3")
    try:
        with db:
            ids = sources.import_rows(
                db, "zotero", sources.read_records(demo / "refs.json")
            )
            sources.claims(db, demo / "edges.csv", "R&D", "bank borrowing", 4)
            assert len(catalog.find(db)) == 1
            doc = evidence.attach(db, demo / "study.txt", paper=ids[0])
            assert evidence.attach(db, demo / "study.txt", paper=ids[0])["reused"]
            hits = evidence.pack(db, 1800, 1, status="pending")
            evidence.review(db, sources.read_records(demo / "review-full.json"), "demo")
            stats = evidence.stats(db)
            assert all(v == 1 for v in stats["papers_confirmed"].values())
            econ.matrix(db, folder / "comparison.csv")
            econ.export(db, folder / "evidence.jsonl", {"status": "confirmed"})
            print(
                catalog.dump(
                    {
                        "synthetic": True,
                        "candidate_hits": doc["hits"],
                        "pack_chars": len(catalog.dump(hits)),
                        "confirmed": stats["papers_confirmed"],
                    }
                )
            )
            print(folder)
    finally:
        db.close()


if __name__ == "__main__":
    main()
