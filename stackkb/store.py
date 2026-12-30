"""Append-only AI summaries, scoped reads and portable knowledge files."""
import json
import re
from collections import Counter

from . import records, search
from .auth import DENIED
from .db import Problem, now

PAGE = 12
CHUNK = 1400
IMPORT_MAX = 1000
# Preserve headroom for other filters on SQLite builds capped at 999 variables.
SHORTLIST_MAX = 800


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def unpack(row):
    data = {k: row[k] for k in records.FIELDS}
    data["tags"] = json.loads(data["tags"])
    return data


def _insert(db, actor, data):
    record = records.normalize(data)
    # Some models leave the example category in place. A single unambiguous
    # tag is a better default. Import must preserve file fields exactly.
    if actor["scope"] == "submit" and record["category"] == "通用":
        hints = {search.norm(t) for t in record["tags"]}
        choices = [c for c in records.CATEGORIES if c != "通用" and search.norm(c) in hints]
        if len(choices) == 1:
            record["category"] = choices[0]
    signature = records.fingerprint(record)
    row = db.execute("SELECT id FROM notes WHERE fingerprint=?", (signature,)).fetchone()
    if row:
        return {"status": "duplicate", "id": row[0]}
    words, flat = search.build(record)
    values = dict(record, owner=actor["id"], ts=now(), tags=compact(record["tags"]),
                  fingerprint=signature, title_key=search.norm(record["title"]), flat=flat)
    nid = db.execute("""INSERT INTO notes(owner,created,updated,title,summary,body,category,
                     tags,source,evidence,fingerprint,title_key,flat)
                     VALUES(:owner,:ts,:ts,:title,:summary,:body,:category,:tags,:source,
                            :evidence,:fingerprint,:title_key,:flat)""", values).lastrowid
    db.executemany("INSERT INTO postings VALUES(?,?,?)",
                   ((term, nid, weight) for term, weight in words.items()))
    return {"status": "live", "id": nid}


def write(db, actor, data):
    if actor["scope"] != "submit":
        raise Problem(DENIED, 403)
    return _insert(db, actor, data)


def delete(db, actor, nid, version):
    if actor["scope"] != "web":
        raise Problem(DENIED, 403)
    row = db.execute("SELECT owner,version FROM notes WHERE id=?", (nid,)).fetchone()
    if not row:
        raise Problem("知识不存在。", 404)
    if not actor["admin"] and row["owner"] != actor["id"]:
        raise Problem(DENIED, 403)
    if type(version) is not int or version != row["version"]:
        raise Problem("条目已变动，请刷新后再操作。", 409)
    db.execute("DELETE FROM notes WHERE id=?", (nid,))
    return {"ok": True}


def revision(db):
    # No edits; IDs are never reused. Together these identify the current set.
    count, last = db.execute("SELECT (SELECT count(*) FROM notes),"
                             "coalesce((SELECT max(id) FROM notes),0)").fetchone()
    return {"total": count, "revision": "%d:%d" % (count, last)}


def clear(db, actor, data):
    if actor["scope"] != "web" or not actor["admin"]:
        raise Problem(DENIED, 403)
    current = revision(db)
    if data.get("revision") != current["revision"]:
        raise Problem("知识库已变化，请刷新后重新确认。", 409)
    if not current["total"] or data.get("confirm") != "清空 %d" % current["total"]:
        raise Problem("请输入正确的确认文字。")
    db.execute("DELETE FROM notes")
    return {"deleted": current["total"]}


def stats(db, actor):
    counts = dict(db.execute("SELECT category,count(*) FROM notes GROUP BY category"))
    tags, spelling = Counter(), {}
    for row in db.execute("SELECT tags FROM notes"):
        for tag in json.loads(row[0]):
            key = search.norm(tag)
            spelling.setdefault(key, tag)
            tags[key] += 1
    return dict(revision(db), counts=counts, categories=records.CATEGORIES,
                tags=[(spelling[k], count) for k, count in tags.most_common(50)])


def integer(value, name, minimum, maximum):
    if not re.fullmatch("[0-9]{1,10}", str(value)) or not minimum <= int(value) <= maximum:
        raise Problem("%s 范围为 %d–%d。" % (name, minimum, maximum))
    return int(value)


def filters(db, actor, params):
    where, args = [], []
    if params.get("mine") == "1":
        where.append("e.owner=?")
        args.append(actor["id"])
    if params.get("category"):
        where.append("e.category=?")
        args.append(params["category"])
    if params.get("tag"):
        tag = search.norm(params["tag"])
        db.create_function("has_tag", 1, lambda s: tag in map(search.norm, json.loads(s)))
        where.append("has_tag(e.tags)")
    query = params.get("q", "").strip()
    direct = re.fullmatch(r"#([1-9][0-9]{0,14})", query)
    if direct:
        where.append("e.id=?")
        args.append(int(direct[1]))
    # Apply filters before ranking so that a stronger hit outside the
    # requested category cannot suppress partial and literal matches.
    subset = None
    if not direct and where:
        subset = ("SELECT e.id" + FROM + "WHERE " + " AND ".join(where), tuple(args))
    scores = None if direct else search.match(db, query, concise=actor["scope"] != "web",
                                               subset=subset)
    order = "e.updated DESC,e.id DESC"
    if scores is not None:
        if not scores:
            where.append("0")
        else:
            recent = params.get("sort", "") == "recent"
            if len(scores) <= SHORTLIST_MAX:
                # Seek by the integer primary key, not a Python UDF invoked
                # once per row in the entire corpus, twice per HTTP query.
                where.append("e.id IN (" + ",".join("?" for _ in scores) + ")")
                args.extend(scores)
            else:
                db.create_function("kb_match", 1, lambda rid: int(rid in scores))
                where.append("kb_match(e.id)")
            if not recent and len(scores) > 1:
                db.create_function("kb_rank", 1, lambda rid: scores.get(rid, 0))
                order = "kb_rank(e.id) DESC," + order
    return " AND ".join(where) or "1", args, order


FROM = " FROM notes e "
META = """SELECT e.id,e.title,e.summary,e.category,e.tags,e.updated,e.created,e.version,e.owner,
         (SELECT name FROM users WHERE id=e.owner) AS author"""


def public_info(row, actor):
    data = dict(row)
    data["tags"] = json.loads(data["tags"])
    owner = data.pop("owner")
    data["deletable"] = bool(actor["admin"] or actor["id"] == owner)
    return data


def clipped(text, size):
    return text if len(text) <= size else text[:size - 1] + "…"


def listing(db, actor, params):
    web = actor["scope"] == "web"
    if set(params) - {"q", "category", "tag", "limit", "offset", "mine", "sort"}:
        raise Problem("不支持的检索参数。")
    limit = integer(params.get("limit", PAGE if web else 3), "limit", 1, 50 if web else 5)
    offset = integer(params.get("offset", 0), "offset", 0, 10000000)
    if not web:
        if not params.get("q", "").strip():
            raise Problem('请输入搜索词，例如 search "UnicodeDecodeError"。')
        params = {k: v for k, v in params.items() if k in ("q", "category", "tag")}
    where, args, order = filters(db, actor, params)
    total = db.execute("SELECT count(*)" + FROM + "WHERE " + where, args).fetchone()[0]
    select = META if web else "SELECT e.id,e.title,e.summary,e.category,e.tags"
    rows = db.execute(select + FROM + "WHERE " + where + " ORDER BY " + order + " LIMIT ? OFFSET ?",
                      args + [limit, offset])
    items = []
    for row in rows:
        if web:
            items.append(public_info(row, actor))
        else:
            items.append(dict(id=row["id"], title=clipped(row["title"], 70),
                              summary=clipped(row["summary"], 125), category=row["category"],
                              tags=[clipped(t, 20) for t in json.loads(row["tags"])[:3]]))
    return dict(total=total, items=items, offset=offset, limit=limit)


def detail(db, actor, nid, params):
    if set(params) - {"offset"}:
        raise Problem("不支持的详情参数。")
    if actor["scope"] == "web":
        row = db.execute(META + ",e.source,e.evidence,e.body" + FROM + "WHERE e.id=?",
                         (nid,)).fetchone()
        if not row:
            raise Problem("知识不存在。", 404)
        return public_info(row, actor)
    row = db.execute("SELECT title,body,source,evidence FROM notes WHERE id=?", (nid,)).fetchone()
    if not row:
        raise Problem("知识不存在。", 404)
    length = len(row["body"])
    offset = integer(params.get("offset", 0), "offset", 0, max(0, length - 1))
    end = min(length, offset + CHUNK)
    result = dict(id=nid, title=row["title"], body=row["body"][offset:end],
                  offset=offset, next=end if end < length else None)
    if not offset:
        result.update(source=row["source"], evidence=clipped(row["evidence"], 320))
    return result


def import_batch(db, actor, data):
    if actor["scope"] != "web":
        raise Problem(DENIED, 403)
    rows = data.get("items")
    if set(data) != {"items"} or not isinstance(rows, list) or not 1 <= len(rows) <= IMPORT_MAX:
        raise Problem("items 应为包含 1–%d 条知识的文件记录数组。" % IMPORT_MAX)
    counts = dict(live=0, duplicate=0, invalid=0)
    errors = []
    for line, record in enumerate(rows, 1):
        try:
            result = _insert(db, actor, record)
        except Problem as exc:
            counts["invalid"] += 1
            if len(errors) < 50:
                errors.append(dict(line=line, message=str(exc)))
        else:
            counts[result["status"]] += 1
    return dict(counts=counts, errors=errors)


def export_into(db, actor, params, file):
    if actor["scope"] != "web":
        raise Problem(DENIED, 403)
    fmt = params.get("format", "json")
    if set(params) - {"format"} or fmt not in ("json", "jsonl"):
        raise Problem("整库导出格式应为 JSON 或 JSONL。")
    # Stable order, no internal IDs, user names, login data or token fields.
    fields = ",".join(records.FIELDS)
    rows = db.execute("SELECT " + fields + " FROM notes ORDER BY id")
    if fmt == "json":
        file.write(b"[")
    count = 0
    for row in rows:
        if fmt == "json" and count:
            file.write(b",")
        file.write(compact(unpack(row)).encode("utf-8") + b"\n")
        count += 1
    if fmt == "json":
        file.write(b"]\n")
    return count
