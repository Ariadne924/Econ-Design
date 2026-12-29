"""SQLite catalog, provenance, conservative identity matching and retrieval."""

import hashlib
import json
import re
import sqlite3
import unicodedata
from pathlib import Path


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def norm(text):
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def doi(value):
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", norm(value))
    return value if re.fullmatch(r"10\.\d{4,9}/\S+", value) else ""


def connect(path):
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
        raise ValueError("Unsupported database version")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS papers(
      id INTEGER PRIMARY KEY, title TEXT NOT NULL, title_key TEXT NOT NULL,
      year TEXT, doi TEXT, authors TEXT, journal TEXT, url TEXT, abstract TEXT);
    CREATE UNIQUE INDEX IF NOT EXISTS by_doi ON papers(doi) WHERE doi!='';
    CREATE INDEX IF NOT EXISTS by_title ON papers(title_key,year);
    CREATE TABLE IF NOT EXISTS origins(
      paper INTEGER REFERENCES papers, source TEXT, ref TEXT, record TEXT,
      created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(paper,source,ref,record));
    CREATE INDEX IF NOT EXISTS by_ref ON origins(source,ref);
    CREATE TABLE IF NOT EXISTS edges(
      paper INTEGER REFERENCES papers, x TEXT, y TEXT, method TEXT, overlap INTEGER,
      details TEXT, UNIQUE(paper,x,y,method,overlap,details));
    CREATE TABLE IF NOT EXISTS docs(
      id INTEGER PRIMARY KEY, paper INTEGER REFERENCES papers, sha TEXT UNIQUE,
      filename TEXT, parser TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS pages(
      doc INTEGER REFERENCES docs, page INTEGER, body TEXT, PRIMARY KEY(doc,page));
    CREATE TABLE IF NOT EXISTS hits(
      id INTEGER PRIMARY KEY, doc INTEGER, page INTEGER, start INTEGER, stop INTEGER,
      field TEXT, quote TEXT, score INTEGER, rule TEXT,
      FOREIGN KEY(doc,page) REFERENCES pages, UNIQUE(doc,page,start,stop,field,rule));
    CREATE INDEX IF NOT EXISTS by_doc ON hits(doc,field);
    CREATE INDEX IF NOT EXISTS by_paper ON docs(paper);
    CREATE TABLE IF NOT EXISTS reviews(
      id INTEGER PRIMARY KEY, hit INTEGER REFERENCES hits, status TEXT, value TEXT,
      reviewer TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE INDEX IF NOT EXISTS by_hit ON reviews(hit,id);
    CREATE TABLE IF NOT EXISTS cache(
      request TEXT PRIMARY KEY, response TEXT, fetched INTEGER);
    CREATE VIEW IF NOT EXISTS evidence AS
      SELECT h.*,d.paper,d.sha,d.filename,r.status,r.value,r.reviewer
      FROM hits h JOIN docs d ON h.doc=d.id LEFT JOIN reviews r
      ON r.id=(SELECT max(id) FROM reviews WHERE hit=h.id);
    PRAGMA user_version=1;
    """)
    return db


def ingest(db, source, item):
    title = str(item.get("title") or "").strip()
    if not title:
        raise ValueError("Missing bibliographic title")
    key = norm(title)
    match = re.search(r"\b(?:18|19|20)\d{2}\b", str(item.get("year", "")))
    year = match[0] if match else ""
    ident = doi(item.get("doi"))
    ref = str(item.get("ref") or ident or "")
    row = None
    if ident:
        row = db.execute("SELECT * FROM papers WHERE doi=?", (ident,)).fetchone()
    if ref and not row:
        row = db.execute(
            """SELECT p.* FROM papers p JOIN origins o ON p.id=o.paper
                             WHERE source=? AND ref=?""",
            (source, ref),
        ).fetchone()
        if row and ident and row["doi"] and row["doi"] != ident:
            raise ValueError("Source ID has conflicting DOIs: " + ref)
    if not row and year:
        options = db.execute(
            "SELECT * FROM papers WHERE title_key=? AND year=?", (key, year)
        ).fetchall()
        if len(options) == 1 and (not ident or not options[0]["doi"]):
            row = options[0]
    meta = [str(item.get(k) or "") for k in ("authors", "journal", "url", "abstract")]
    if row:
        pid = row["id"]
        db.execute(
            """UPDATE papers SET year=coalesce(nullif(year,''),?),
           doi=coalesce(nullif(doi,''),?), authors=coalesce(nullif(authors,''),?),
           journal=coalesce(nullif(journal,''),?), url=coalesce(nullif(url,''),?),
           abstract=coalesce(nullif(abstract,''),?) WHERE id=?""",
            (year, ident, *meta, pid),
        )
    else:
        pid = db.execute(
            "INSERT INTO papers VALUES(NULL,?,?,?,?,?,?,?,?)",
            (title, key, year, ident, *meta),
        ).lastrowid
    db.execute(
        "INSERT OR IGNORE INTO origins(paper,source,ref,record) VALUES(?,?,?,?)",
        (pid, source, ref, dump(item)),
    )
    return pid


def concept(text, term):
    """Whole English tokens, literal fragments for scripts without word spaces."""
    pre = r"(?<![a-z0-9])" if re.match("[a-z0-9]", term) else ""
    post = r"(?![a-z0-9])" if re.search("[a-z0-9]$", term) else ""
    return bool(re.search(pre + re.escape(term) + post, text))


def find(db, topic="", x="", y="", limit=10, offset=0):
    if bool(x) != bool(y):
        raise ValueError("Use both --x and --y")
    params = []
    filters = []
    if topic:
        for term in norm(topic).split():
            filters.append("""(instr(fold(p.title||' '||p.abstract||' '||p.doi),?)
              OR EXISTS(SELECT 1 FROM origins o WHERE o.paper=p.id AND instr(fold(o.record),?))
              OR EXISTS(SELECT 1 FROM evidence e WHERE e.paper=p.id AND
              coalesce(e.status,'')!='rejected' AND instr(fold(e.quote||coalesce(e.value,'')),?)))""")
            params.extend([term] * 3)
    if x:
        db.create_function("concept", 2, concept)
        filters.append("concept(g.x,?) AND concept(g.y,?)")
        params.extend([norm(x), norm(y)])
    db.create_function("fold", 1, norm)
    select = "p.id,p.title,p.year,p.doi"
    base = "papers p"
    if x:
        select += ",g.x,g.y,g.method,g.overlap,g.details"
        base += " JOIN edges g ON p.id=g.paper"
    sql = (
        "SELECT "
        + select
        + " FROM "
        + base
        + " WHERE "
        + (" AND ".join(filters) or "1")
    )
    sql += (
        " ORDER BY "
        + ("g.overlap DESC," if x else "")
        + "p.year DESC,p.id LIMIT ? OFFSET ?"
    )
    rows = []
    for row in db.execute(sql, (*params, limit, offset)):
        result = dict(row)
        result["sources"] = [
            s[0]
            for s in db.execute(
                "SELECT DISTINCT source FROM origins WHERE paper=?", (row["id"],)
            )
        ]
        result["docs"] = [
            s[0] for s in db.execute("SELECT id FROM docs WHERE paper=?", (row["id"],))
        ]
        rows.append(result)
    return rows
