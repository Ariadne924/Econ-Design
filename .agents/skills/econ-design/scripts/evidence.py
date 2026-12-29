"""Rule-based candidates, optional semantic review, bounded context and audit."""

import io
import json
import re
from collections import Counter

from catalog import digest, dump, ingest

VERSION = "rules-1"
PATTERNS = {
    "definition": r"\b(?:measur(?:e|es|ed|ing)|defin(?:e|ed|ition)|proxy|constructed|scaled by|ratio of)\b|定义为|衡量|度量|代理变量|指标构造|占比",
    "formula": r"[=＝≡]|(?:divided|scaled|deflated) by|ratio of .{1,55} to |除以|之比|比值|取自然对数|计算公式",
    "mechanism": r"\b(?:mechanisms?|channels?|mediating|mediated by|hypothes[ie]s|operates through|theory predicts)\b|传导|中介效应|作用机制|理论机制|理论分析|研究假说|通过.{1,24}影响",
    "data": r"\b(?:CSMAR|Wind database|Compustat|CRSP|DealScan|Orbis|data (?:come|are|from|source|set)|sample (?:consists|covers|includes)|database|dataset|survey of)\b|数据来源|数据库|样本选取|数据来自|样本期间|国泰安|万得",
    "controls": r"\b(?:control(?:ling|led|s)? for|control variables?|covariates?|vector of controls|additional controls)\b|控制变量|控制了|协变量|控制以下|控制如下",
    "model": r"\b(?:OLS|2SLS|logit|probit|fixed effects?|regress(?:ion|ions)?|specification|estimate the following|econometric model|GMM|Poisson)\b|计量模型|估计模型|回归|固定效应|随机效应|模型设定",
    "identification": r"\b(?:identification|identifying assumption|instrumental variables?|IV|DID|RDD|RCT|regression discontinuity|natural experiment|parallel trends?|synthetic control|event[- ]study|dif+erences?[- ]in[- ]dif+erences?)\b|识别策略|工具变量|双重差分|断点回归|平行趋势|自然实验|合成控制|外生冲击",
    "robustness": r"\b(?:robustness|sensitivity (?:analysis|test|check)|placebo|falsification|alternative (?:measures?|specifications?|definitions?)|subsample|leave-one-out)\b|稳健性|安慰剂|敏感性分析|替换.{0,8}变量|更换.{0,8}指标|剔除.{1,12}样本",
}
RULES = {k: re.compile(v, re.I) for k, v in PATTERNS.items()}
LABELS = {
    "definition": {
        "assets": r"total assets|总资产|资产总额",
        "sales": r"sales|revenue|营业收入|销售收入",
    },
    "data": {
        "CSMAR": "CSMAR|国泰安",
        "Wind": "Wind database|万得",
        "Compustat": "Compustat",
        "CRSP": "CRSP",
        "DealScan": "DealScan",
        "Orbis": "Orbis",
    },
    "model": {
        "FE": "fixed effects?|固定效应",
        "OLS": r"\bOLS\b|最小二乘",
        "2SLS": "2SLS|两阶段最小二乘",
        "GMM": "GMM|广义矩",
        "Logit": "logit",
        "Probit": "probit",
    },
    "identification": {
        "DiD": r"\bDID\b|dif+erences?[- ]in[- ]dif+erences?|双重差分",
        "IV": r"\bIV\b|instrumental variables?|工具变量",
        "RDD": r"\bRDD\b|regression discontinuity|断点回归",
        "parallel_trends": "parallel trends?|平行趋势",
        "RCT": r"\bRCT\b|随机对照",
        "SCM": "synthetic control|合成控制",
        "event_study": "event[- ]study|事件研究",
    },
    "robustness": {
        "placebo": "placebo|安慰剂",
        "alternative_measure": "alternative measures?|替换.{0,8}变量",
        "subsample": "subsample|子样本",
        "sensitivity": "sensitivity|敏感性",
    },
}


def cues(field, quote):
    """Conservative surface forms only, never inferred facts."""
    import unicodedata

    text = " ".join(unicodedata.normalize("NFKC", quote).split())
    tags = [
        key
        for key, pattern in LABELS.get(field, {}).items()
        if re.search(pattern, text, re.I)
    ]
    output = {"mentions": tags} if tags else {}
    if field == "formula":
        match = re.search(r"([\w.&]+(?:\[[^\]]+\])?)\s*[=≡]\s*([^。;；]{2,130})", text)
        if match:
            output.update(lhs=match[1], rhs_fragment=match[2].rstrip("."))
    if field in ("controls", "definition", "mechanism"):
        trigger = RULES[field].search(text)
        if trigger:
            output["fragment"] = text[trigger.end() :].strip(" ,，:：")[:160]
    return output


def extract(data, suffix):
    if suffix == ".pdf":
        try:
            import pypdf
        except ImportError as exc:
            raise ValueError("Install pypdf for PDF extraction") from exc
        reader = pypdf.PdfReader(io.BytesIO(data))
        pages = [p.extract_text() or "" for p in reader.pages]
        parser = "pypdf-" + pypdf.__version__
    elif suffix in (".txt", ".md"):
        pages = data.decode("utf-8-sig").split("\f")
        parser = "utf8"
    else:
        raise ValueError("Use PDF, UTF-8 TXT or Markdown")
    if not any(t.strip() for t in pages):
        raise ValueError(
            "No text layer. OCR separately and retain the original page order."
        )
    return pages, parser


def locate(db, doc, n, body):
    # Split on sentence boundaries. Preserve the exact page text and offsets.
    for sentence in re.finditer(r".+?(?:[。！？!?]|\.(?=\s|$)|\n\s*\n|\Z)", body, re.S):
        text = sentence[0]
        if len(text.strip()) < 4:
            continue
        search = re.sub(
            r"\s", " ", text.translate(str.maketrans({"ﬁ": "fi", "ﬀ": "ff", "ﬂ": "fl"}))
        )
        for field, regex in RULES.items():
            first = regex.search(search)
            if not first:
                continue
            lead = len(text) - len(text.lstrip())
            center = first.start() - sum(c in "ﬁﬀﬂ" for c in text[: first.start()])
            left = max(lead, center - 130)
            right = min(left + 360, len(text.rstrip()))
            if right <= left:
                continue
            start, stop = sentence.start() + left, sentence.start() + right
            if field == "mechanism" and re.search(
                "null hypothesis|原假设", search, re.I
            ):
                continue
            score = 1 + int(
                bool(re.search(r"\b(?:we|our)\b|本文|本研究", search, re.I))
            )
            if re.search("for example|hypothetical|say,|假设有|举例", search, re.I):
                score -= 2
            score += int(len(regex.findall(search)) > 1)
            if field == "formula" and re.search(r"[=＝≡]", search):
                score += 1
            if re.search(
                r"robustness checks?|measured (?:as|by)|defined as|data from|本文采用",
                search,
                re.I,
            ):
                score += 1
            db.execute(
                "INSERT OR IGNORE INTO hits VALUES(NULL,?,?,?,?,?,?,?,?)",
                (doc, n, start, stop, field, body[start:stop], score, VERSION),
            )


def attach(db, path, paper=None, title=None, year=None, doi=None):
    data = path.read_bytes()
    sha = digest(data)
    old = db.execute("SELECT id,paper FROM docs WHERE sha=?", (sha,)).fetchone()
    if old:
        if paper and paper != old["paper"]:
            raise ValueError("That file is already attached to another paper")
        if doi:
            from catalog import doi as canonical

            existing = db.execute(
                "SELECT doi FROM papers WHERE id=?", (old["paper"],)
            ).fetchone()[0]
            if canonical(doi) != existing:
                raise ValueError("File already indexed with different metadata")
        return {"paper": old["paper"], "doc": old["id"], "reused": True}
    pages, parser = extract(data, path.suffix.lower())
    if not paper:
        paper = ingest(
            db, "local", dict(title=title or path.stem, year=year, doi=doi, ref=sha)
        )
    doc = db.execute(
        "INSERT INTO docs(paper,sha,filename,parser) VALUES(?,?,?,?)",
        (paper, sha, path.name, parser),
    ).lastrowid
    for n, body in enumerate(pages, 1):
        db.execute("INSERT INTO pages VALUES(?,?,?)", (doc, n, body))
        locate(db, doc, n, body)
    return {
        "paper": paper,
        "doc": doc,
        "reused": False,
        "pages": len(pages),
        "sparse_pages": [n for n, t in enumerate(pages, 1) if len(t.strip()) < 30],
        "hits": db.execute("SELECT count(*) FROM hits WHERE doc=?", (doc,)).fetchone()[
            0
        ],
    }


def mark(db, doc, page, field, quote):
    if field not in RULES or not 1 <= len(quote.strip()) <= 600 or len(quote) > 600:
        raise ValueError("Invalid field or quote length")
    body = db.execute(
        "SELECT body FROM pages WHERE doc=? AND page=?", (doc, page)
    ).fetchone()
    if not body or body[0].count(quote) != 1:
        raise ValueError("Quote must occur exactly once on this page")
    start = body[0].index(quote)
    db.execute(
        "INSERT OR IGNORE INTO hits VALUES(NULL,?,?,?,?,?,?,?,?)",
        (doc, page, start, start + len(quote), field, quote, 4, "manual"),
    )
    return db.execute(
        """SELECT id FROM hits WHERE doc=? AND page=? AND field=?
                       AND quote=? AND rule='manual'""",
        (doc, page, field, quote),
    ).fetchone()[0]


def check(db, hit):
    r = db.execute(
        """SELECT e.*,p.body FROM evidence e JOIN pages p USING(doc,page)
                       WHERE e.id=?""",
        (hit,),
    ).fetchone()
    if not r or r["body"][r["start"] : r["stop"]] != r["quote"]:
        raise ValueError(f"Unknown or inconsistent evidence #{hit}")
    return r


def review(db, records, reviewer):
    if not reviewer.strip():
        raise ValueError("Missing reviewer")
    for item in records:
        r = check(db, item["hit"])
        if item["quote"] != r["quote"]:
            raise ValueError(f"Quote mismatch for hit {r['id']}")
        status = item["status"]
        value = item.get("value", {})
        if status not in ("confirmed", "rejected", "proposed", "pending"):
            raise ValueError("Invalid review status")
        if not isinstance(value, dict) or (
            status in ("confirmed", "proposed")
            and not str(value.get("summary") or "").strip()
        ):
            raise ValueError("A structured value with summary is required")
        if status == "confirmed" and reviewer.casefold().startswith(
            ("llm", "agent", "codex")
        ):
            raise ValueError("Model annotations must be proposed, not confirmed")
        db.execute(
            "INSERT INTO reviews(hit,status,value,reviewer) VALUES(?,?,?,?)",
            (r["id"], status, dump(value), reviewer),
        )
    return {"reviewed": len(records)}


def rows(db, paper=None, field=None, status=None, term="", doc=None):
    cond = ["1"]
    args = []
    for key, v in (("paper", paper), ("field", field), ("doc", doc)):
        if v is not None:
            cond.append("e." + key + "=?")
            args.append(v)
    if status:
        cond.append("coalesce(e.status,'pending')=?")
        args.append(status)
    if term:
        cond.append("instr(lower(e.quote||coalesce(e.value,'')),lower(?))")
        args.append(term)
    sql = (
        """SELECT e.*,p.title,p.doi,p.year FROM evidence e JOIN papers p ON p.id=e.paper
             WHERE """
        + " AND ".join(cond)
        + """ ORDER BY e.score DESC,e.id"""
    )
    for r in db.execute(sql, args):
        obj = dict(r)
        obj["status"] = obj["status"] or "pending"
        obj["value"] = json.loads(obj["value"] or "{}")
        yield obj


def pack(db, budget, per_field, **filters):
    # Budget applies to the serialized JSON array, including IDs and quotes.
    bins = {k: [] for k in RULES}
    for r in rows(db, **filters):
        slot = bins[r["field"]]
        if len(slot) < per_field:
            slot.append(r)
    result = []
    seen = {}
    used = 2
    for rank in range(per_field):
        for slot in bins.values():
            if rank >= len(slot):
                continue
            r = slot[rank]
            loc = (r["doc"], r["page"], r["start"], r["stop"])
            if loc in seen and r["status"] == "pending":
                previous = seen[loc]
                newer = {
                    **previous,
                    "also": {**previous.get("also", {}), r["field"]: r["id"]},
                }
                extra = len(dump(newer)) - len(dump(previous))
                if used + extra <= budget:
                    previous.update(newer)
                    used += extra
                continue
            item = {k: r[k] for k in ("paper", "doc", "page", "field", "quote")}
            item["hit"] = r["id"]
            if r["value"]:
                item.update(value=r["value"], status=r["status"])
            elif filters.get("status") != "pending":
                item["status"] = r["status"]
            size = len(dump(item)) + bool(result)
            if used + size <= budget:
                result.append(item)
                if r["status"] == "pending":
                    seen[loc] = item
                used += size
    return result


def stats(db, **filters):
    all_papers = {r[0] for r in db.execute("SELECT id FROM papers")}
    if filters.get("paper"):
        all_papers &= {filters["paper"]}
    by_field = {f: set() for f in RULES}
    confirmed = {f: set() for f in RULES}
    counts = Counter()
    groups = {}
    for r in rows(db, **filters):
        counts[r["status"]] += 1
        if r["status"] != "rejected":
            by_field[r["field"]].add(r["paper"])
        if r["status"] == "confirmed":
            confirmed[r["field"]].add(r["paper"])
            tag = r["value"].get("label")
            if tag:
                groups.setdefault((r["field"], str(tag)), set()).add(r["paper"])
    return {
        "papers_in_scope": len(all_papers),
        "hits": dict(counts),
        "papers_with_leads": {k: len(v) for k, v in by_field.items()},
        "papers_confirmed": {k: len(v) for k, v in confirmed.items()},
        "confirmed_labels": [
            [k, v, len(ids)] for (k, v), ids in sorted(groups.items())
        ],
    }
