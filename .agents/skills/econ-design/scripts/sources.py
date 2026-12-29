"""Opt-in discovery. Never promote discovery metadata to page evidence."""

import csv
import json
import re
import time
from urllib import error, parse, request

from catalog import concept, digest, dump, ingest, norm

ELS = "https://econlit-api.onrender.com/api/search"
ZOT = "http://127.0.0.1:23119/api/users/0/items/top"
GRAPH = "https://raw.githubusercontent.com/prashgarg/CausalClaimsInEconomics/main/analysis_data/core/graph_aggregated/"
HASHES = [
    "562f7d351f73f3dd4b990e0723839245d412378cfd5609972f749906383eb02d",
    "bae7a1c02ba6f88e352d9df2743c030dc18aa54d18151bf8f4ae554f8f59c6ce",
    "ad8f9007f9874838ff65eecc4f9a1851387c98f464520a265864cca35db2cd30",
]


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url, local=False):
    opener = (
        request.build_opener(request.ProxyHandler({}), NoRedirect())
        if local
        else request.build_opener()
    )
    req = request.Request(url, headers={"User-Agent": "econ-design/1.0"})
    for attempt in range(2):
        try:
            with opener.open(req, timeout=6 if local else 45) as response:
                data = response.read(24_000_001)
                if len(data) > 24_000_000:
                    raise ValueError("Unexpected response size")
                return data
        except error.HTTPError as exc:
            if local and exc.code == 403:
                raise ValueError(
                    "Zotero Local API disabled. Import CSL JSON instead."
                ) from exc
            retry = exc.headers.get("Retry-After", "3")
            if (
                attempt
                or exc.code not in (429, 503)
                or not retry.isdigit()
                or int(retry) > 30
            ):
                raise
            time.sleep(int(retry))
        except (error.URLError, TimeoutError):
            if attempt or local:
                raise
            time.sleep(2)


def online(db, source, query, limit=10, offset=0, refresh=False):
    local = source == "zotero"
    opts = {"q": query, "limit": limit}
    opts.update(
        {"start": offset, "v": 3, "qmode": "everything"}
        if local
        else {"offset": offset}
    )
    url = (ZOT if local else ELS) + "?" + parse.urlencode(opts)
    now = int(time.time())
    cache = db.execute(
        "SELECT response,fetched FROM cache WHERE request=?", (url,)
    ).fetchone()
    cached = bool(
        cache and not refresh and now - cache["fetched"] < (300 if local else 86400)
    )
    payload = json.loads(cache["response"] if cached else get(url, local))
    rows = payload if local else payload["results"]
    if not isinstance(rows, list):
        raise ValueError("Invalid search response")
    ids = import_rows(db, source, rows)
    if not cached:
        db.execute(
            "INSERT OR REPLACE INTO cache VALUES(?,?,?)", (url, dump(payload), now)
        )
    return {
        "cached": cached,
        "ids": ids,
        "total": None if local else payload.get("total_results"),
    }


def authors(items):
    if isinstance(items, str):
        return items
    return ", ".join(
        str(
            a.get("literal")
            or a.get("name")
            or " ".join(
                filter(
                    None,
                    [
                        a.get("given") or a.get("firstName"),
                        a.get("family") or a.get("lastName"),
                    ],
                )
            )
        )
        if isinstance(a, dict)
        else str(a)
        for a in items or []
    )


def parse_um(text):
    rows = []
    for line in text.splitlines():
        m = re.match(r"^\[([\w-]+)\]\s+(.+)\s+\((\d{4})\)\s*$", line.strip())
        if m:
            rows.append(dict(zip(("cite_key", "title", "year"), m.groups())))
    if not rows:
        raise ValueError("No Undermind [Key] Title (YYYY) lines. Use normalized JSON.")
    return rows


def import_rows(db, source, rows, workspace=""):
    if source == "undermind" and not workspace:
        raise ValueError("Set --workspace to disambiguate Undermind keys")
    if isinstance(rows, dict):
        rows = rows.get("items", rows.get("results", rows.get("result", [rows])))
    if source == "undermind" and isinstance(rows, str):
        rows = parse_um(rows)
    ids = []
    for raw in rows:
        r = raw.get("data", raw)
        if r.get("itemType") in ("attachment", "note", "annotation"):
            continue
        issued = r.get("issued") or {}
        date = (
            issued.get("date-parts", [[""]])[0][0]
            if isinstance(issued, dict)
            else issued
        )
        ref = r.get("ref", "")
        if source == "zotero":
            ref = r.get("key") or raw.get("key") or r.get("id", "")
            if str(ref).isnumeric():
                ref = ""
        if source == "undermind":
            key = r.get("cite_key") or r.get("key")
            if not key:
                raise ValueError("Undermind requires cite_key")
            ref = workspace + ":" + key
        item = {
            "title": r.get("title"),
            "year": r.get("year") or r.get("date") or date,
            "doi": r.get("doi") or r.get("DOI"),
            "ref": ref,
            "journal": r.get("journal")
            or r.get("publicationTitle")
            or r.get("container-title"),
            "authors": authors(
                r.get("authors") or r.get("creators") or r.get("author")
            ),
            "abstract": r.get("abstract") or r.get("abstractNote"),
            "url": r.get("url") or r.get("URL"),
        }
        for k in ("open_access_url", "replication", "snippet"):
            if r.get(k):
                item[k] = r[k]
        ids.append(ingest(db, source, item))
    return list(dict.fromkeys(ids))


def read_records(path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".txt":
        return text
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return json.loads(text)


def fetch_graph(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for i, expected in enumerate(HASHES, 1):
        path = folder / f"claim_graph_edge_metadata_part{i:02}.parquet"
        data = path.read_bytes() if path.exists() else get(GRAPH + path.name)
        if digest(data) != expected:
            raise ValueError(
                "Unexpected Causal Claims snapshot. Check upstream or use a separate folder."
            )
        if not path.exists():
            path.write_bytes(data)
    return {"verified_shards": len(HASHES)}


def matching(path, x, y):
    if path.suffix.lower() != ".parquet":
        for row in read_records(path):
            if x in norm(row["cause"]) and y in norm(row["effect"]):
                yield row
        return
    try:
        import pyarrow.compute as pc
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise ValueError("Install pyarrow to read the official graph") from exc
    cols = (
        "paper_id title year cause effect edge_overlap causal_inference_method "
        "is_method_causal_inference jel_cause jel_effect sources_of_exogenous_variation"
    ).split()
    graph = pq.ParquetFile(path)
    for batch in graph.iter_batches(
        columns=[c for c in cols if c in graph.schema.names]
    ):
        mask = pc.and_(
            pc.match_substring(batch.column("cause"), x, ignore_case=True),
            pc.match_substring(batch.column("effect"), y, ignore_case=True),
        )
        yield from batch.filter(mask).to_pylist()


def claims(db, path, x, y, minimum=1):
    x, y = norm(x), norm(y)
    if not x or not y:
        raise ValueError("Provide two nonempty concept fragments")
    paths = (
        sorted(path.glob("claim_graph_edge_metadata_part*.parquet"))
        if path.is_dir()
        else [path]
    )
    if not paths:
        raise ValueError("No graph shards. Run fetch-claims first.")
    added = matched = 0
    papers = set()
    for f in paths:
        fingerprint = digest(f.read_bytes())
        for row in matching(f, x, y):
            if not (concept(norm(row["cause"]), x) and concept(norm(row["effect"]), y)):
                continue
            overlap = int(float(row.get("edge_overlap") or 0))
            if overlap < minimum:
                continue
            pid = ingest(
                db,
                "claims",
                dict(
                    title=row["title"],
                    year=row.get("year"),
                    ref=row["paper_id"],
                    doi=row.get("doi"),
                    file=f.name,
                    sha256=fingerprint,
                ),
            )
            details = {
                k: row.get(k)
                for k in (
                    "is_method_causal_inference",
                    "jel_cause",
                    "jel_effect",
                    "sources_of_exogenous_variation",
                )
            }
            added += db.execute(
                "INSERT OR IGNORE INTO edges VALUES(?,?,?,?,?,?)",
                (
                    pid,
                    norm(row["cause"]),
                    norm(row["effect"]),
                    row.get("causal_inference_method") or "",
                    overlap,
                    dump(details),
                ),
            ).rowcount
            matched += 1
            papers.add(pid)
    return {
        "shards": len(paths),
        "matched": matched,
        "papers": len(papers),
        "new_edges": added,
    }
