"""Knowledge operations. The caller supplies an authenticated actor and transaction."""
import json
import re
from collections import Counter

from . import audit, search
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
    data = {k: row[k] for k in audit.FIELDS}
    data["tags"] = json.loads(data["tags"])
    return data


def note_row(db, actor, nid, version=None):
    row = db.execute("SELECT * FROM notes WHERE id=?", (nid,)).fetchone()
    if not row:
        raise Problem("知识不存在。", 404)
    if not actor["admin"] and row["owner"] != actor["id"]:
        raise Problem(DENIED, 403)
    if type(version) is not int or version != row["version"]:
        raise Problem("内容已变动，请重新打开最新版本再操作。", 409)
    return row


def find_duplicate(db, actor, signature, exclude):
    row = db.execute("""SELECT e.stage,n.id,n.owner FROM editions e JOIN notes n ON n.id=e.note
                        WHERE fingerprint=? AND note!=? ORDER BY e.stage LIMIT 1""",
                     (signature, exclude)).fetchone()
    if not row:
        return None
    visible = row["stage"] == "live" or (actor["scope"] == "web" and
                                          (actor["admin"] or row["owner"] == actor["id"]))
    return {"status": "duplicate", "id": row["id"] if visible else None,
            "message": "相同正文已存在，已跳过。"}


def write(db, actor, data, nid=None, version=None):
    if actor["scope"] not in ("web", "submit") or (nid and actor["scope"] != "web"):
        raise Problem(DENIED, 403)
    uid = actor["id"]
    current = None
    if nid:
        note_row(db, actor, nid, version)
        current = db.execute("""SELECT * FROM editions WHERE note=?
                                ORDER BY stage DESC LIMIT 1""", (nid,)).fetchone()
    record = audit.normalize(data)
    # Some small models copy the example's default category even when they
    # supply an unambiguous category tag. Don't reinterpret explicit web edits.
    if actor["scope"] == "submit" and record["category"] == "通用":
        hints = {search.norm(t) for t in record["tags"]}
        choices = [cat for cat in audit.CATEGORIES if cat != "通用" and search.norm(cat) in hints]
        if len(choices) == 1:
            record["category"] = choices[0]
    if current and unpack(current) == record:
        return dict(status="unchanged", id=nid, stage=current["stage"], message="内容没有变化。")
    signature = audit.fingerprint(record)
    duplicate = find_duplicate(db, actor, signature, nid or 0)
    if duplicate:
        return duplicate
    samples = audit.sketch(record["body"])
    score, reasons = audit.assess(db, record, samples, nid or 0)
    stage = "pending" if reasons else "live"
    words, flat = search.build(record)
    ts = now()
    if not nid:
        nid = db.execute("INSERT INTO notes(owner,created) VALUES(?,?)", (uid, ts)).lastrowid
    else:
        db.execute("UPDATE notes SET version=version+1 WHERE id=?", (nid,))
        db.execute("DELETE FROM editions WHERE note=? AND (stage='pending' OR ?='live')",
                   (nid, stage))
    values = dict(record, tags=compact(record["tags"]), note=nid, stage=stage, editor=uid,
                  updated=ts, fingerprint=signature, title_key=search.norm(record["title"]),
                  flat=flat, score=score, reasons=compact(reasons))
    rid = db.execute("""INSERT INTO editions(note,stage,editor,updated,title,summary,body,category,
                      tags,source,evidence,fingerprint,title_key,flat,score,reasons)
                      VALUES(:note,:stage,:editor,:updated,:title,:summary,:body,:category,:tags,
                      :source,:evidence,:fingerprint,:title_key,:flat,:score,:reasons)""",
                     values).lastrowid
    db.executemany("INSERT INTO postings VALUES(?,?,?)",
                   ((term, rid, weight) for term, weight in words.items()))
    db.executemany("INSERT INTO sketches VALUES(?,?)", ((sample, rid) for sample in samples))
    return {"status": stage, "id": nid, "score": score, "reasons": reasons}


def review(db, actor, nid, data):
    if not actor["admin"]:
        raise Problem(DENIED, 403)
    note_row(db, actor, nid, data.get("version"))
    if not db.execute("SELECT 1 FROM editions WHERE note=? AND stage='pending'", (nid,)).fetchone():
        raise Problem("没有待审核版本。", 409)
    action = data.get("action")
    if action == "approve":
        db.execute("DELETE FROM editions WHERE note=? AND stage='live'", (nid,))
        db.execute("UPDATE editions SET stage='live',reviewer=?,updated=? WHERE note=?",
                   (actor["id"], now(), nid))
    elif action == "reject":
        db.execute("DELETE FROM editions WHERE note=? AND stage='pending'", (nid,))
        if not db.execute("SELECT 1 FROM editions WHERE note=?", (nid,)).fetchone():
            db.execute("DELETE FROM notes WHERE id=?", (nid,))
    else:
        raise Problem("审核操作应为 approve 或 reject。")
    db.execute("UPDATE notes SET version=version+1 WHERE id=?", (nid,))
    return {"ok": True, "action": action}


def delete(db, actor, nid, version):
    note_row(db, actor, nid, version)
    db.execute("DELETE FROM notes WHERE id=?", (nid,))
    return {"ok": True}


def star(db, actor, nid, enabled):
    if type(enabled) is not bool:
        raise Problem("starred 必须是布尔值。")
    if not db.execute("SELECT 1 FROM editions WHERE note=? AND stage='live'", (nid,)).fetchone():
        raise Problem("知识不存在。", 404)
    if enabled:
        db.execute("INSERT OR IGNORE INTO stars VALUES(?,?)", (actor["id"], nid))
    else:
        db.execute("DELETE FROM stars WHERE user_id=? AND note=?", (actor["id"], nid))
    return {"starred": enabled}


def stats(db, actor):
    counts = dict(db.execute("""SELECT category,count(*) FROM editions
                              WHERE stage='live' GROUP BY category"""))
    pending = db.execute("""SELECT count(*) FROM editions e JOIN notes n ON n.id=e.note
                          WHERE e.stage='pending' AND (? OR n.owner=?)""",
                         (actor["admin"], actor["id"])).fetchone()[0]
    starred = db.execute("SELECT count(*) FROM stars WHERE user_id=?", (actor["id"],)).fetchone()[0]
    tags, spelling = Counter(), {}
    for row in db.execute("SELECT tags FROM editions WHERE stage='live'"):
        for tag in json.loads(row[0]):
            key = search.norm(tag)
            spelling.setdefault(key, tag)
            tags[key] += 1
    return dict(total=sum(counts.values()), counts=counts, pending=pending, starred=starred,
                tags=[(spelling[k], count) for k, count in tags.most_common(50)],
                categories=audit.CATEGORIES)


def integer(value, name, minimum, maximum):
    if not re.fullmatch("[0-9]{1,10}", str(value)) or not minimum <= int(value) <= maximum:
        raise Problem("%s 范围为 %d–%d。" % (name, minimum, maximum))
    return int(value)


def filters(db, actor, params):
    stage = params.get("stage", "live")
    if stage not in ("live", "pending"):
        raise Problem("未知的知识状态。")
    if actor["scope"] != "web" and stage != "live":
        raise Problem(DENIED, 403)
    where = ["e.stage=?"]
    args = [stage]
    if stage == "pending" and not actor["admin"]:
        where.append("n.owner=?")
        args.append(actor["id"])
    if params.get("mine") == "1":
        where.append("n.owner=?")
        args.append(actor["id"])
    if params.get("starred") == "1":
        where.append("EXISTS(SELECT 1 FROM stars WHERE user_id=? AND note=n.id)")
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
        where.append("n.id=?")
        args.append(int(direct[1]))
    # Compute rankings and fallback matches inside the requested scope. An
    # unrelated stronger hit outside a tag, category, or a private review queue
    # must not suppress a relevant result. Never splice user input into SQL.
    subset = None
    if not direct and len(where) > 1:
        subset = ("SELECT e.rid" + FROM + " WHERE " + " AND ".join(where), tuple(args))
    scores = None if direct else search.match(db, query, stage, concise=actor["scope"] != "web",
                                               subset=subset)
    order = "e.updated DESC,e.note DESC"
    if scores is not None:
        if not scores:
            where.append("0")
        else:
            recent = params.get("sort", "") == "recent"
            if len(scores) <= SHORTLIST_MAX:
                # Seek by the integer primary key, not a Python UDF invoked
                # once per row in the entire corpus, twice per HTTP query.
                where.append("e.rid IN (" + ",".join("?" for _ in scores) + ")")
                args.extend(scores)
            else:
                db.create_function("kb_match", 1, lambda rid: int(rid in scores))
                where.append("kb_match(e.rid)")
            if not recent and len(scores) > 1:
                db.create_function("kb_rank", 1, lambda rid: scores.get(rid, 0))
                order = "kb_rank(e.rid) DESC," + order
    return " AND ".join(where), args, order


FROM = " FROM editions e JOIN notes n ON n.id=e.note "
META = """SELECT e.note AS id,e.stage,e.title,e.summary,e.category,e.tags,e.score,
         e.updated,e.reasons,n.created,n.version,n.owner,
         (SELECT name FROM users WHERE id=n.owner) AS author,
         (SELECT name FROM users WHERE id=e.editor) AS editor_name,
         (SELECT name FROM users WHERE id=e.reviewer) AS reviewer,
         EXISTS(SELECT 1 FROM stars WHERE user_id=? AND note=n.id) AS starred,
         EXISTS(SELECT 1 FROM editions WHERE note=n.id AND stage='pending') AS has_pending,
         EXISTS(SELECT 1 FROM editions WHERE note=n.id AND stage='live') AS has_live"""


def public_info(row, actor):
    data = dict(row)
    data["tags"] = json.loads(data["tags"])
    data["reasons"] = json.loads(data["reasons"])
    data["editable"] = bool(actor["admin"] or actor["id"] == data["owner"])
    if not data["editable"]:
        data["has_pending"] = False
    return data


def clipped(text, size):
    return text if len(text) <= size else text[:size - 1] + "…"


def listing(db, actor, params):
    web = actor["scope"] == "web"
    limit = integer(params.get("limit", PAGE if web else 3), "limit", 1, 50 if web else 5)
    offset = integer(params.get("offset", 0), "offset", 0, 10000000)
    if not web:
        if not params.get("q", "").strip():
            raise Problem('请输入搜索词，例如 search "UnicodeDecodeError"。')
        params = {k: v for k, v in params.items() if k in ("q", "category", "tag", "stage")}
    where, args, order = filters(db, actor, params)
    total = db.execute("SELECT count(*)" + FROM + "WHERE " + where, args).fetchone()[0]
    select = META if web else "SELECT e.note AS id,e.title,e.summary,e.category,e.tags"
    rows = db.execute(select + FROM + "WHERE " + where + " ORDER BY " + order + " LIMIT ? OFFSET ?",
                      ([actor["id"]] if web else []) + args + [limit, offset])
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
    stage = params.get("stage", "live")
    if stage not in ("live", "pending"):
        raise Problem("未知的知识状态。")
    if actor["scope"] != "web":
        if stage != "live":
            raise Problem(DENIED, 403)
        row = db.execute("SELECT * FROM editions WHERE note=? AND stage='live'", (nid,)).fetchone()
        if not row:
            raise Problem("未找到已发布的知识。", 404)
        length = len(row["body"])
        offset = integer(params.get("offset", 0), "offset", 0, max(0, length - 1))
        end = min(length, offset + CHUNK)
        result = dict(id=nid, title=row["title"], body=row["body"][offset:end],
                      offset=offset, next=end if end < length else None)
        if not offset:
            result.update(source=row["source"], evidence=clipped(row["evidence"], 320))
        return result
    row = db.execute(META + ",e.source,e.evidence,e.body" + FROM + "WHERE n.id=? AND e.stage=?",
                     (actor["id"], nid, stage)).fetchone()
    if not row or (stage == "pending" and not actor["admin"] and row["owner"] != actor["id"]):
        raise Problem("未找到该版本。", 404)
    return public_info(row, actor)


def parse_batch(text, fmt):
    if not isinstance(text, str) or not text.strip():
        raise Problem("请上传文件或粘贴 JSON 内容。")
    text = text.lstrip("\ufeff").strip()
    if fmt not in ("auto", "json", "jsonl"):
        raise Problem("格式应为 JSON 或 JSONL。")
    if fmt != "jsonl":
        try:
            obj = json.loads(text)
        except (ValueError, RecursionError):
            if fmt == "json" or text.startswith("[") or "\n" not in text:
                raise Problem("JSON 格式错误，请检查引号、逗号和换行。")
        else:
            if isinstance(obj, dict) and "items" in obj:
                obj = obj["items"]
            rows = obj if isinstance(obj, list) else [obj]
            return list(enumerate(rows, 1))
    result = []
    for i, line in enumerate(text.split("\n"), 1):
        if line.strip():
            try:
                obj = json.loads(line)
            except (ValueError, RecursionError):
                obj = None
            result.append((i, obj))
            if len(result) > IMPORT_MAX:
                break
    return result


def import_batch(db, actor, data):
    preview = data.get("preview", True)
    if type(preview) is not bool:
        raise Problem("preview 必须为布尔值。")
    rows = parse_batch(data.get("text"), data.get("format", "auto"))
    if not 1 <= len(rows) <= IMPORT_MAX:
        raise Problem("每批请提交 1–%d 条知识。" % IMPORT_MAX)
    counts = dict(live=0, pending=0, duplicate=0, invalid=0)
    items = []
    db.execute("SAVEPOINT batch")
    try:
        for number, record in rows:
            try:
                result = write(db, actor, record)
            except Problem as exc:
                result = {"status": "invalid", "message": str(exc)}
            counts[result["status"]] += 1
            title = record.get("title", "") if isinstance(record, dict) else ""
            result.update(line=number, title=title[:100] if isinstance(title, str) else "")
            items.append(result)
    finally:
        if preview:
            db.execute("ROLLBACK TO batch")
        db.execute("RELEASE batch")
    return dict(preview=preview, counts=counts, items=items)


def export_into(db, actor, params, file):
    fmt = params.get("format", "json")
    if fmt not in ("json", "jsonl"):
        raise Problem("格式应为 JSON 或 JSONL。")
    where, args, order = filters(db, actor, params)
    fields = ",".join("e." + k for k in audit.FIELDS)
    rows = db.execute("SELECT " + fields + FROM + " WHERE " + where + " ORDER BY " + order, args)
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
