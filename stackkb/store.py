"""AI summaries, validation upgrades, scoped reads and portable knowledge files."""
import hashlib
import json
import re
from collections import Counter
from contextlib import closing

from . import diversity, records, search
from .auth import DENIED
from .db import Problem, connect, now, transaction

PAGE = 12
CHUNK = 1400
IMPORT_MAX = 1000
MAX_OBSERVATIONS = 16
# Preserve headroom for other filters on SQLite builds capped at 999 variables.
SHORTLIST_MAX = 800


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def unpack(row):
    data = {k: row[k] for k in records.FIELDS}
    data["tags"] = json.loads(data["tags"])
    if row["validation"]:
        data["validation"] = json.loads(row["validation"])
    return data


def _validation(record):
    if not isinstance(record, dict):
        record = dict(record)
    value = record.get("validation")
    return json.loads(value) if isinstance(value, str) and value else value or {}


def _observations(db, nid, actor=None):
    # Portable files and token clients never receive account names or IDs.
    if not actor or actor["scope"] != "web":
        return [dict(row) for row in db.execute(
            "SELECT source,evidence FROM observations WHERE note=? ORDER BY id", (nid,))]
    rows = db.execute("""SELECT o.id,o.source,o.evidence,u.name AS author,o.created,
                          o.author AS contributor,n.owner FROM observations o
                          JOIN users u ON u.id=o.author JOIN notes n ON n.id=o.note
                          WHERE o.note=? ORDER BY o.id""", (nid,))
    results = []
    for row in rows:
        item = dict(row)
        users = (item.pop("contributor"), item.pop("owner"))
        item["deletable"] = actor["admin"] or actor["id"] in users
        results.append(item)
    return results


def _import_observations(items):
    if not isinstance(items, list) or len(items) > MAX_OBSERVATIONS:
        raise Problem("补充记录应为最多 %d 条的数组。" % MAX_OBSERVATIONS, 422)
    result = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {"source", "evidence"}:
            raise Problem("补充记录只接受 source 和 evidence。", 422)
        # Apply the same length, control character and secret checks as the note.
        value = records.normalize(dict(item, title="补充记录", body="复验"))
        if not records.has_evidence(value["evidence"]):
            raise Problem("补充记录需要填写实际观察结果。", 422)
        result.append(dict(source=value["source"], evidence=value["evidence"]))
    return result


def _store_index(db, nid, words):
    db.executemany("INSERT INTO postings VALUES(?,?,?)",
                   ((term, nid, weight) for term, weight in words.items()))


def _reindex(db, nid, record, observations):
    words, flat = search.build(record, observations)
    db.execute("UPDATE notes SET flat=?,version=version+1 WHERE id=?", (flat, nid))
    db.execute("DELETE FROM postings WHERE rid=?", (nid,))
    _store_index(db, nid, words)


def _similar(db, nid, title):
    # No fuzzy match can suppress a write or replace another note.
    matches = db.execute("SELECT id FROM notes WHERE replace(title_key,' ','')=? "
                         "AND id<>? ORDER BY id DESC LIMIT ?",
                         (search.norm(title).replace(" ", ""), nid, diversity.WINDOW - 1))
    grouped = {}
    diversity.rerank(db, [nid] + [other[0] for other in matches], grouped)
    return [key for key, parent in grouped.items() if parent == nid][:3]


def _insert(db, actor, data, feedback=False):
    submitted = actor["scope"] == "submit"
    additions = []
    if not submitted and isinstance(data, dict) and "observations" in data:
        data = data.copy()
        additions = _import_observations(data.pop("observations"))
    record = records.normalize(data)
    if submitted:
        records.check_submission(record)
    # Some models leave the example category in place. A single unambiguous
    # tag is a better default. Import must preserve file fields exactly.
    if submitted and record["category"] == "通用":
        hints = {search.norm(t) for t in record["tags"]}
        choices = [c for c in records.CATEGORIES if c != "通用" and search.norm(c) in hints]
        if len(choices) == 1:
            record["category"] = choices[0]
    signature = records.fingerprint(record)
    row = db.execute("SELECT * FROM notes WHERE fingerprint=?", (signature,)).fetchone()
    existing = []
    validation_changed = validation_conflict = False
    if row:
        nid = row["id"]
        if records.has_evidence(record["evidence"]):
            additions.insert(0, dict(source=record["source"], evidence=record["evidence"]))
        incoming = record["validation"]
        original = unpack(row)
        current = _validation(original)
        incoming_rank = records.VALIDATION_RANK.get(incoming.get("status"), -1)
        current_rank = records.VALIDATION_RANK.get(current.get("status"), -1)
        fills_gap = incoming != current and any(
            incoming.get(key) and not current.get(key) for key in ("answer_contract", "url"))
        if incoming and (incoming_rank > current_rank or incoming_rank == current_rank and fills_gap):
            validation_changed = True
            record = dict(original, validation=incoming)
        else:
            validation_conflict = bool(incoming and incoming != current)
            record = original
        existing = _observations(db, nid)
    by_text = {item["evidence"]: item for item in existing}
    for item in additions:
        if item["evidence"] != record["evidence"]:
            by_text.setdefault(item["evidence"], item)
    if len(by_text) > MAX_OBSERVATIONS:
        raise Problem("合并后超出每条知识最多 %d 条补充记录的限制。" % MAX_OBSERVATIONS, 422)
    observations = list(by_text.values())
    added = observations[len(existing):]
    if row:
        if validation_changed:
            db.execute("UPDATE notes SET validation=?,updated=? WHERE id=?",
                       (compact(record["validation"]), now(), nid))
        if added or validation_changed:
            _reindex(db, nid, record, observations)
    else:
        words, flat = search.build(record, observations)
        values = dict(record, owner=actor["id"], ts=now(), tags=compact(record["tags"]),
                      validation=compact(record["validation"]) if record["validation"] else "",
                      fingerprint=signature, title_key=search.norm(record["title"]), flat=flat)
        nid = db.execute("""INSERT INTO notes(owner,created,updated,title,summary,body,category,
                         tags,source,evidence,validation,fingerprint,title_key,flat)
                         VALUES(:owner,:ts,:ts,:title,:summary,:body,:category,:tags,:source,
                                :evidence,:validation,:fingerprint,:title_key,:flat)""", values).lastrowid
        _store_index(db, nid, words)
    result = dict(status="duplicate" if row else "live", id=nid)
    if added:
        db.executemany("INSERT INTO observations(note,author,created,source,evidence) VALUES(?,?,?,?,?)",
                       ((nid, actor["id"], now(), item["source"], item["evidence"]) for item in added))
        result["observations_added"] = len(added)
    if validation_changed:
        result["validation_updated"] = True
    if feedback:
        result["warnings"] = _warnings(record, observations)
        if validation_conflict:
            result["warnings"].append("已有验证级别或答案契约不同，未覆盖原记录，请人工复核。")
        if not row:
            result["similar"] = _similar(db, nid, record["title"])
    return result


def _warnings(record, observations):
    record = dict(record)
    record["validation"] = _validation(record)
    if observations and not records.has_evidence(record["evidence"]):
        record["evidence"] = observations[0]["evidence"]
    return records.quality_warnings(record)


def write(db, actor, data, feedback=False):
    if actor["scope"] != "submit":
        raise Problem(DENIED, 403)
    return _insert(db, actor, data, feedback)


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


def remove_observation(db, actor, nid, oid, version):
    if actor["scope"] != "web":
        raise Problem(DENIED, 403)
    row = db.execute("""SELECT n.*,o.author AS contributor FROM notes n
                        JOIN observations o ON o.note=n.id WHERE n.id=? AND o.id=?""",
                     (nid, oid)).fetchone()
    if not row:
        raise Problem("补充记录不存在。", 404)
    if not actor["admin"] and actor["id"] not in (row["owner"], row["contributor"]):
        raise Problem(DENIED, 403)
    if type(version) is not int or version != row["version"]:
        raise Problem("条目已变动，请刷新后再操作。", 409)
    db.execute("DELETE FROM observations WHERE id=? AND note=?", (oid, nid))
    _reindex(db, nid, unpack(row), _observations(db, nid))
    return {"ok": True}


def audit_retrieval(db, actor, action, query="", results=0, nid=None, run_id=""):
    if actor["scope"] not in ("read", "submit"):
        return
    if action not in ("search", "show", "evidence"):
        raise ValueError("invalid retrieval action")
    run_id = run_id if re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", run_id or "") else ""
    digest = hashlib.sha256(query.encode("utf-8")).hexdigest() if query else ""
    values = (actor["id"], now(), action, nid, digest, len(query), results, run_id)
    statement = """INSERT INTO retrievals(actor,created,action,note,query_hash,query_chars,results,run_id)
                VALUES(?,?,?,?,?,?,?,?)"""
    path = db.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        db.execute(statement, values)
        return
    # A GET holds a read transaction. Use an independent short write connection
    # so audit inserts never try to upgrade that transaction or block readers.
    with closing(connect(path)) as audit_db, transaction(audit_db):
        audit_db.execute(statement, values)


def retrieval_history(db, actor, params):
    if not actor["admin"]:
        raise Problem(DENIED, 403)
    if set(params) - {"limit"}:
        raise Problem("不支持的审计参数。")
    limit = integer(params.get("limit", 100), "limit", 1, 500)
    rows = db.execute("""SELECT id,created,action,note,query_hash,query_chars,results,run_id
                     FROM retrievals ORDER BY id DESC LIMIT ?""", (limit,))
    return {"items": [dict(row) for row in rows]}


def revision(db):
    # Observations and validation upgrades invalidate open delete/clear confirmations, too.
    count, last, extra, observation, versions = db.execute(
        "SELECT (SELECT count(*) FROM notes),coalesce((SELECT max(id) FROM notes),0),"
        "(SELECT count(*) FROM observations),coalesce((SELECT max(id) FROM observations),0),"
        "coalesce((SELECT sum(version) FROM notes),0)").fetchone()
    return {"total": count, "revision": "%d:%d:%d:%d:%d" % (count, last, extra, observation, versions)}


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
    if "validation" in data:
        data["validation"] = _validation(data)
        if not data["validation"]:
            data.pop("validation")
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
    sql = select + FROM + "WHERE " + where + " ORDER BY " + order + " LIMIT ? OFFSET ?"
    grouped = {}
    if web or total <= 1:
        rows = db.execute(sql, args + [limit, offset])
    else:
        # Group the same leading candidates for every page, including offset
        # requests. Full results remain available in the browser and by ID.
        head = {row["id"]: row for row in db.execute(sql, args + [diversity.WINDOW, 0])}
        ranked = diversity.rerank(db, list(head), grouped)
        distinct = [head[nid] for nid in ranked if nid not in grouped]
        total -= len(grouped)
        rows = distinct[offset:offset + limit]
        if len(rows) < limit and total > len(distinct):
            start = max(len(head), offset + len(grouped))
            rows.extend(db.execute(sql, args + [limit - len(rows), start]))
    items = []
    for row in rows:
        if web:
            items.append(public_info(row, actor))
        else:
            items.append(dict(id=row["id"], title=clipped(row["title"], 70),
                              summary=clipped(row["summary"], 125), category=row["category"],
                              tags=[clipped(t, 20) for t in json.loads(row["tags"])[:3]]))
    result = dict(total=total, items=items, offset=offset, limit=limit)
    if grouped:
        visible = {row["id"] for row in items}
        for child, parent in grouped.items():
            if parent in visible:
                result.setdefault("similar", {}).setdefault(str(parent), []).append(child)
    return result


def detail(db, actor, nid, params):
    if params == {"part": "evidence"}:
        row = db.execute("SELECT id,title,source,evidence,validation FROM notes WHERE id=?", (nid,)).fetchone()
        if not row:
            raise Problem("知识不存在。", 404)
        result = dict(row, observations=_observations(db, nid, actor))
        result["validation"] = _validation(result)
        if not result["validation"]:
            result.pop("validation")
        return result
    if set(params) - {"offset"}:
        raise Problem("不支持的详情参数。")
    if actor["scope"] == "web":
        row = db.execute(META + ",e.source,e.evidence,e.validation,e.body" + FROM + "WHERE e.id=?",
                         (nid,)).fetchone()
        if not row:
            raise Problem("知识不存在。", 404)
        observations = _observations(db, nid, actor)
        return dict(public_info(row, actor), observations=observations,
                    warnings=_warnings(row, observations))
    row = db.execute("SELECT title,body,source,evidence,validation FROM notes WHERE id=?", (nid,)).fetchone()
    if not row:
        raise Problem("知识不存在。", 404)
    length = len(row["body"])
    offset = integer(params.get("offset", 0), "offset", 0, max(0, length - 1))
    end = min(length, offset + CHUNK)
    result = dict(id=nid, title=row["title"], body=row["body"][offset:end],
                  offset=offset, next=end if end < length else None)
    if not offset:
        observations = _observations(db, nid)
        result.update(source=row["source"], evidence=row["evidence"],
                      observation_count=len(observations), warnings=_warnings(row, observations))
        validation = _validation(row)
        if validation:
            result["validation"] = validation
    return result


def import_batch(db, actor, data):
    if actor["scope"] != "web":
        raise Problem(DENIED, 403)
    rows = data.get("items")
    if set(data) != {"items"} or not isinstance(rows, list) or not 1 <= len(rows) <= IMPORT_MAX:
        raise Problem("items 应为包含 1–%d 条知识的文件记录数组。" % IMPORT_MAX)
    counts = dict(live=0, duplicate=0, invalid=0)
    added = 0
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
            added += result.get("observations_added", 0)
    return dict(counts=counts, errors=errors, observations_added=added)


def export_into(db, actor, params, file):
    if actor["scope"] != "web":
        raise Problem(DENIED, 403)
    fmt = params.get("format", "json")
    if set(params) - {"format"} or fmt not in ("json", "jsonl"):
        raise Problem("整库导出格式应为 JSON 或 JSONL。")
    # Stable order, no internal IDs, user names, login data or token fields.
    fields = ",".join(records.FIELDS) + ",validation"
    rows = db.execute("SELECT id," + fields + " FROM notes ORDER BY id")
    # Stream both tables in note order, without a query per exported row.
    extra = iter(db.execute("SELECT note,source,evidence FROM observations ORDER BY note,id"))
    current = next(extra, None)
    if fmt == "json":
        file.write(b"[")
    count = 0
    for row in rows:
        if fmt == "json" and count:
            file.write(b",")
        item = unpack(row)
        while current and current["note"] == row["id"]:
            item.setdefault("observations", []).append(
                dict(source=current["source"], evidence=current["evidence"]))
            current = next(extra, None)
        file.write(compact(item).encode("utf-8") + b"\n")
        count += 1
    if fmt == "json":
        file.write(b"]\n")
    return count
