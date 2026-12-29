"""Econ Design CLI. All operations except els, zotero and fetch-claims are offline."""

import argparse
import csv
import json
import os
import sqlite3
import sys
from pathlib import Path

import catalog as cat
import evidence as ev
import sources as src


def positive(text):
    number = int(text)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--db", default=os.environ.get("ECON_DESIGN_DB", ".econ-design/design.sqlite3")
    )
    commands = p.add_subparsers(dest="cmd", required=True)

    def sub(name, helptext):
        return commands.add_parser(name, help=helptext, description=helptext)

    for name in ("els", "zotero", "find"):
        a = sub(
            name,
            {
                "els": "Search Economics Literature Search",
                "zotero": "Read Zotero desktop",
                "find": "Search catalog, labels and directed edges",
            }[name],
        )
        a.add_argument("query", nargs="?" if name == "find" else None, default="")
        a.add_argument("--limit", type=positive, default=10)
        a.add_argument("--offset", type=int, default=0)
        if name == "find":
            a.add_argument("--x", default="")
            a.add_argument("--y", default="")
        else:
            a.add_argument("--refresh", action="store_true")
    a = sub("import", "Import local metadata or Undermind result text")
    a.add_argument("source", choices=["zotero", "undermind", "els", "other"])
    a.add_argument("path", type=Path)
    a.add_argument("--workspace", default="")
    a = sub("fetch-claims", "Fetch and verify three official Causal Claims shards")
    a.add_argument("folder", type=Path)
    a = sub("claims", "Import only X to Y matches from Parquet shards or CSV")
    a.add_argument("path", type=Path)
    a.add_argument("--x", required=True)
    a.add_argument("--y", required=True)
    a.add_argument("--minimum", type=int, default=1, help="Minimum edge_overlap")
    a = sub("show", "Read paper provenance and available documents")
    a.add_argument("paper", type=positive)
    a = sub("scan", "Locate a literal phrase in indexed pages, independent of rules")
    a.add_argument("term")
    a.add_argument("--paper", type=positive)
    a.add_argument("--limit", type=positive, default=5)
    a = sub("attach", "Index paper PDF or UTF-8 text with form feeds between pages")
    a.add_argument("path", type=Path)
    group = a.add_mutually_exclusive_group(required=True)
    group.add_argument("--paper", type=positive)
    group.add_argument("--title")
    a.add_argument("--year")
    a.add_argument("--doi")
    a = sub("batch", "Index a trusted CSV manifest of local documents")
    a.add_argument("path", type=Path)
    a = sub("matrix", "Export one row per paper version with inline locators")
    a.add_argument("path", type=Path)
    a.add_argument("--paper", type=positive, action="append")
    a.add_argument("--include-proposed", action="store_true")
    for name in ("pack", "stats", "export"):
        a = sub(
            name,
            {
                "pack": "Bounded excerpts, pending by default",
                "stats": "Count distinct papers by field and review status",
                "export": "Write evidence to a new CSV or JSONL file",
            }[name],
        )
        a.add_argument("--paper", type=positive)
        if name == "stats":
            continue
        a.add_argument("--doc", type=positive)
        a.add_argument("--field", choices=ev.RULES)
        a.add_argument("--term", default="")
        a.add_argument(
            "--status",
            choices=["pending", "confirmed", "proposed", "rejected", "all"],
            default="pending" if name == "pack" else "confirmed",
        )
        if name == "pack":
            a.add_argument("--budget", type=positive, default=3200)
            a.add_argument("--per-field", type=positive, default=2)
        else:
            a.add_argument("path", type=Path)
    a = sub("context", "Read a bounded passage near a hit")
    a.add_argument("hit", type=positive)
    a.add_argument("--radius", type=positive, default=240)
    a = sub("page", "Read a short page window, including missed tables or appendix")
    a.add_argument("doc", type=positive)
    a.add_argument("page", type=positive)
    a.add_argument("--start", type=int, default=0)
    a.add_argument("--length", type=positive, default=1200)
    a = sub("mark", "Add an exact quote missed by the rules")
    a.add_argument("doc", type=positive)
    a.add_argument("page", type=positive)
    a.add_argument("field", choices=ev.RULES)
    a.add_argument("quote")
    a = sub("review", "Apply an atomic batch of reviewed or proposed annotations")
    a.add_argument("path", type=Path)
    a.add_argument("--by", required=True)
    a = sub("audit", "Recheck quote offsets and optionally compare original file hash")
    a.add_argument("doc", type=positive)
    a.add_argument("--file", type=Path)
    return p.parse_args()


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export(db, path, filters):
    if path.suffix not in (".csv", ".jsonl"):
        raise ValueError("Choose .csv or .jsonl")
    count = 0
    csv_mode = path.suffix == ".csv"
    with path.open(
        "x", encoding="utf-8-sig" if csv_mode else "utf-8", newline=""
    ) as out:
        for record in ev.rows(db, **filters):
            record["rule_cues"] = ev.cues(record["field"], record["quote"])
            if csv_mode:
                record["value"] = cat.dump(record["value"])
                record["rule_cues"] = cat.dump(record["rule_cues"])
                if not count:
                    writer = csv.DictWriter(out, fieldnames=record)
                    writer.writeheader()
                writer.writerow({k: safe_cell(v) for k, v in record.items()})
            else:
                out.write(cat.dump(record) + "\n")
            count += 1
    return {"rows": count, "status": filters["status"] or "all"}


def matrix(db, path, papers=None, include_proposed=False):
    if path.suffix != ".csv":
        raise ValueError("Matrix output must be a new CSV")
    columns = ["paper", "title", "year", "doi", "doc", "filename", "sha", *ev.RULES]
    count = 0
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in db.execute("""SELECT p.id AS paper,p.title,p.year,p.doi,d.id AS doc,
            d.filename,d.sha FROM papers p LEFT JOIN docs d ON d.paper=p.id ORDER BY p.id,d.id"""):
            if papers and row["paper"] not in papers:
                continue
            fields = {k: [] for k in ev.RULES}
            if row["doc"]:
                statuses = (
                    ("confirmed", "proposed") if include_proposed else ("confirmed",)
                )
                for status in statuses:
                    for hit in ev.rows(db, doc=row["doc"], status=status):
                        fields[hit["field"]].append(
                            f"{hit['value']['summary']} [{status}, p.{hit['page']}, #{hit['id']}]"
                        )
            out = dict(row)
            out.update(
                {
                    k: " | ".join(v) or ("unverified" if row["doc"] else "no document")
                    for k, v in fields.items()
                }
            )
            writer.writerow({k: safe_cell(v) for k, v in out.items()})
            count += 1
    return {"versions_or_metadata": count}


def batch(db, path):
    if path.suffix != ".csv":
        raise ValueError("Expected CSV with path,paper or path,title,year,doi")
    base = path.resolve().parent
    records = src.read_records(path)
    docs = []
    for record in records:
        f = (base / record["path"]).resolve()
        if not f.is_relative_to(base):
            raise ValueError("Document must be within the manifest directory")
        pid = int(record["paper"]) if record.get("paper") else None
        if not pid and not record.get("title"):
            raise ValueError("Each document needs paper ID or title")
        docs.append(
            ev.attach(
                db,
                f,
                paper=pid,
                title=record.get("title"),
                year=record.get("year"),
                doi=record.get("doi"),
            )
        )
    return {
        "files": len(docs),
        "reused": sum(row["reused"] for row in docs),
        "first": docs[:5],
    }


def run(db, a):
    if a.cmd == "matrix":
        return matrix(db, a.path, a.paper, a.include_proposed)
    if a.cmd == "batch":
        return batch(db, a.path)
    cmd = a.cmd
    if cmd in ("els", "zotero", "find"):
        if a.limit > 100 or a.offset < 0:
            raise ValueError("Use limit 1..100 and offset >= 0")
        if cmd == "find":
            return cat.find(db, a.query, a.x, a.y, a.limit, a.offset)
        return src.online(db, cmd, a.query, a.limit, a.offset, a.refresh)
    if cmd == "import":
        ids = src.import_rows(db, a.source, src.read_records(a.path), a.workspace)
        return {"papers": len(ids), "first_ids": ids[:20]}
    if cmd == "fetch-claims":
        return src.fetch_graph(a.folder)
    if cmd == "claims":
        return src.claims(db, a.path, a.x, a.y, a.minimum)
    if cmd == "scan":
        import re

        if not a.term.strip():
            raise ValueError("Empty search term")
        pattern = re.compile(r"\s+".join(map(re.escape, a.term.split())), re.I)
        found = []
        for r in db.execute(
            """SELECT paper,doc,page,body FROM pages JOIN docs ON docs.id=pages.doc
                             WHERE (? IS NULL OR paper=?) ORDER BY doc,page""",
            (a.paper, a.paper),
        ):
            for m in pattern.finditer(r["body"]):
                found.append(
                    dict(
                        paper=r["paper"],
                        doc=r["doc"],
                        page=r["page"],
                        start=m.start(),
                        excerpt=r["body"][max(0, m.start() - 80) : m.end() + 100],
                    )
                )
                if len(found) >= min(a.limit, 50):
                    return found
        return found
    if cmd == "show":
        p = db.execute(
            "SELECT id,title,authors,year,journal,doi,url FROM papers WHERE id=?",
            (a.paper,),
        ).fetchone()
        if not p:
            raise ValueError("Unknown paper")
        result = dict(p)
        result["sources"] = []
        for o in db.execute("SELECT * FROM origins WHERE paper=?", (a.paper,)):
            record = json.loads(o["record"])
            result["sources"].append(
                {
                    "source": o["source"],
                    "ref": o["ref"],
                    "created": o["created"],
                    **{
                        k: record[k]
                        for k in (
                            "url",
                            "open_access_url",
                            "replication",
                            "file",
                            "sha256",
                        )
                        if record.get(k)
                    },
                }
            )
        result["documents"] = [
            dict(d) for d in db.execute("SELECT * FROM docs WHERE paper=?", (a.paper,))
        ]
        return result
    if cmd == "attach":
        if a.paper and (a.year or a.doi):
            raise ValueError("Use paper ID alone or supply title with metadata")
        return ev.attach(db, a.path, a.paper, a.title, a.year, a.doi)
    if cmd == "stats":
        return ev.stats(db, paper=a.paper)
    if cmd in ("pack", "export"):
        filters = dict(
            paper=a.paper,
            doc=a.doc,
            field=a.field,
            term=a.term,
            status=None if a.status == "all" else a.status,
        )
        if cmd == "pack":
            if a.budget < 2:
                raise ValueError("Budget must allow at least []")
            return ev.pack(db, a.budget, a.per_field, **filters)
        return export(db, a.path, filters)
    if cmd == "context":
        r = ev.check(db, a.hit)
        radius = min(a.radius, 2000)
        return {
            "doc": r["doc"],
            "page": r["page"],
            "start": r["start"],
            "before": r["body"][max(0, r["start"] - radius) : r["start"]],
            "quote": r["quote"],
            "after": r["body"][r["stop"] : r["stop"] + radius],
        }
    if cmd == "page":
        r = db.execute(
            "SELECT body FROM pages WHERE doc=? AND page=?", (a.doc, a.page)
        ).fetchone()
        if not r or a.start < 0:
            raise ValueError("Invalid page or offset")
        return {
            "chars": len(r[0]),
            "text": r[0][a.start : a.start + min(a.length, 4000)],
        }
    if cmd == "mark":
        return {"hit": ev.mark(db, a.doc, a.page, a.field, a.quote)}
    if cmd == "review":
        return ev.review(db, src.read_records(a.path), a.by)
    if cmd == "audit":
        doc = db.execute("SELECT * FROM docs WHERE id=?", (a.doc,)).fetchone()
        if not doc:
            raise ValueError("Unknown document")
        if a.file and cat.digest(a.file.read_bytes()) != doc["sha"]:
            raise ValueError("Source file has changed")
        ids = db.execute("SELECT id FROM hits WHERE doc=?", (a.doc,)).fetchall()
        for row in ids:
            ev.check(db, row[0])
        return {"checked": len(ids), "file_checked": bool(a.file), "sha256": doc["sha"]}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    a = cli()
    db = cat.connect(a.db)
    try:
        with db:
            result = run(db, a)
        print(cat.dump(result))
    finally:
        db.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error, IndexError) as exc:
        sys.exit(f"econ-design: {exc}")
