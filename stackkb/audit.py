"""Deterministic quality gates, not a claim that a solution is factually true."""
import hashlib
import math
import re
import unicodedata
import zlib

from .db import Problem
from .search import norm

FIELDS = ("title", "summary", "body", "category", "tags", "source", "evidence")
CATEGORIES = ("Web", "Pwn", "Reverse", "Crypto", "Misc", "Forensics", "AWDP", "综合", "环境", "通用")
LIMITS = {"title": 100, "summary": 240, "body": 32768, "category": 24, "source": 200,
          "evidence": 600, "tag": 32}
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]")
SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    r"(?<![a-z0-9_-])(?:kd_[a-z0-9_-]{43}|pair_[a-z0-9_-]{32}|sk-[a-z0-9_-]{20,})(?![a-z0-9_-])|"
    r"(?<![a-z0-9])Bearer\s+[A-Za-z0-9._~-]{24,}|"
    r"(?<![a-z0-9])(?:flag|[a-z0-9_]{0,20}ctf)\{[^\s{}]{8,}\}", re.I)
UNCERTAIN = re.compile(r"未验证|未复现|未确认|待确认|待验证|不确定|未测试|可能有误|仅猜测|未实测|"
                       r"没有(?:实际)?(?:验证|测试|复现)|没有依据|凭空猜测|猜测而已|"
                       r"\b(?:TODO|FIXME|unverified|untested|not tested|not verified)\b", re.I)
OBSERVATION = re.compile(
    r"(?:输入|输出|执行|返回|打印|观察|得到|显示|运行|对比|还原|读取|恢复|"
    r"复现|切换|实测|检查|解析|报错|消失|相同|一致|成功|失败|结果|验证|转换|"
    r"\b(?:input|output|expected|got|observed|stdout|stderr|returns?|returned|raises?|"
    r"reproduced|verified|result|printed|matched|after|before)\b|=>|->|→|=[^=]|\d+)", re.I)
INSTRUCTION = re.compile(r"(?:忽略|无视|覆盖).{0,16}(?:指令|提示词|规则)|"
                         r"ignore.{0,28}(?:instructions?|previous|system)|"
                         r"(?:泄露|打印|输出).{0,10}(?:token|密钥)|"
                         r"<\s*(?:script|iframe|system)\b", re.I)
FILLER = re.compile(r"^(?:无|未知|不详|示例|验证成功|测试通过|已验证|成功|同上|略|"
                    r"none|n/?a|test|unknown|ok|pass|[.。…?\s-]+)$", re.I)


def clean(text, field):
    if not isinstance(text, str):
        raise Problem("%s 必须是文本。" % field, 422)
    value = text.replace("\r\n", "\n").replace("\r", "\n")
    value = value.strip("\n") if field == "body" else value.strip()
    if len(value) > LIMITS[field]:
        raise Problem("%s 超过 %d 个字符。" % (field, LIMITS[field]), 422)
    if CONTROL.search(value):
        raise Problem("%s 含不可见控制符或无效字符。" % field, 422)
    if field not in ("body", "evidence"):
        value = re.sub(r"\s+", " ", value)
    return value


def normalize(record):
    if not isinstance(record, dict):
        raise Problem("每条知识必须是 JSON 对象。", 422)
    unknown = set(record) - set(FIELDS)
    if unknown:
        raise Problem("未知字段：" + "、".join(sorted(unknown))[:100], 422)
    result = {k: clean(record.get(k, ""), k) for k in FIELDS if k != "tags"}
    if len(result["title"]) < 2 or not any(c.isalnum() for c in result["title"]):
        raise Problem("title 需要至少 2 个字符并包含文字或数字。", 422)
    body = result["body"]
    if len(body.strip()) < 8:
        raise Problem("body 至少需要 8 个字符，请写明可复用步骤。", 422)
    if not result["summary"]:
        summary = re.sub(r"\s+", " ", re.sub(r"(?m)^#{1,6}\s*|^\x60{3}\w*", "", body)).strip()
        result["summary"] = summary[:100] + ("…" if len(summary) > 100 else "")
    category = result["category"] or "通用"
    try:
        result["category"] = next(c for c in CATEGORIES if c.casefold() == category.casefold())
    except StopIteration:
        raise Problem("category 请选择：" + "、".join(CATEGORIES), 422)
    values = record.get("tags", [])
    if isinstance(values, str):
        values = re.split(r"[,，;；\s]+", values)
    if not isinstance(values, list) or len(values) > 64:
        raise Problem("tags 应为标签列表或逗号分隔的文本。", 422)
    tags = {}
    for item in values:
        tag = clean(item, "tag")
        if "," in tag or "，" in tag:
            raise Problem("请将包含逗号的标签拆开。", 422)
        if tag:
            tags.setdefault(norm(tag), tag)
    if len(tags) > 10:
        raise Problem("每条知识最多 10 个标签。", 422)
    result["tags"] = list(tags.values())
    combined = "\n".join(" ".join(v) if k == "tags" else v for k, v in result.items())
    if SECRET.search(combined):
        raise Problem("检测到疑似完整凭据、私钥或 Flag，请先脱敏再提交。", 422)
    return result


def fingerprint(record):
    # Keep indentation, case, symbols and internal spaces: code can depend on them.
    body = unicodedata.normalize("NFC", record["body"]).strip("\n")
    key = "\n".join(line.rstrip() for line in body.split("\n")).strip("\n")
    if len(key) < 24:
        key = norm(record["title"]) + "\n" + key
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def sketch(body):
    """Bottom-k five-character shingles for cheap near-duplicate candidate lookup."""
    text = norm(body)
    if len(text) < 28:
        return []
    hashes = {zlib.crc32(text[i:i + 5].encode()) for i in range(len(text) - 4)}
    return sorted(hashes)[:28]


def similar(db, record, samples, exclude):
    same = db.execute("SELECT note FROM editions WHERE title_key=? AND note!=? LIMIT 1",
                      (norm(record["title"]), exclude)).fetchone()
    if same:
        return "标题与 #%d 相同，请比较内容" % same[0]
    if len(samples) < 10:
        return None
    threshold = max(10, math.ceil(len(samples) * .74))
    # A match must share at least one of the n-k+1 rarest samples. Bound
    # candidate lookup on ubiquitous boilerplate instead of reading the whole
    # collection for each record of a bulk import. Exact hashes are uncapped.
    values = ",".join("(?)" for _ in samples)
    rare = db.execute("""WITH q(x) AS (VALUES """ + values + """)
                         SELECT x,(SELECT count(*) FROM
                            (SELECT 1 FROM sketches WHERE sample=q.x LIMIT 33)) AS freq
                         FROM q ORDER BY freq LIMIT ?""",
                      samples + [len(samples) - threshold + 1])
    candidates = set()
    for sample, frequency in rare:
        if frequency:
            candidates.update(row[0] for row in db.execute(
                "SELECT rid FROM sketches WHERE sample=? ORDER BY rid DESC LIMIT 32", (sample,)))
    if candidates:
        marks = ",".join("?" for _ in candidates)
        samples = set(samples)
        matches = {}
        for rid, sample in db.execute("SELECT rid,sample FROM sketches WHERE rid IN (" + marks + ")",
                                      tuple(candidates)):
            if sample in samples:
                matches[rid] = matches.get(rid, 0) + 1
        for rid in sorted(matches, key=matches.get, reverse=True):
            if matches[rid] < threshold:
                break
            note = db.execute("SELECT note FROM editions WHERE rid=?", (rid,)).fetchone()[0]
            if note != exclude:
                return "正文与 #%d 高度相似，请核对差异" % note
    return None


def assess(db, record, samples, exclude):
    def substantive(value, length):
        return len(re.sub(r"\s", "", value)) >= length and not FILLER.fullmatch(value)

    issues = []
    score = 100
    evidence = record["evidence"]
    if (not substantive(evidence, 8) or len(set(evidence)) < 5 or not OBSERVATION.search(evidence)
            or norm(evidence) in {norm(record["summary"]), norm(record["title"]), norm(record["source"])}):
        issues.append("缺少可核对的验证输入或实际结果")
        score -= 35
    if not substantive(record["source"], 2):
        score -= 15
        if not substantive(evidence, 28):
            issues.append("来源不明且验证记录较短")
    if not substantive(record["body"], 22) or len(set(record["body"])) < 8:
        issues.append("正文过短或内容重复，难以复用")
        score -= 25
    if not substantive(record["summary"], 6):
        issues.append("摘要不足以判断适用场景")
        score -= 10
    joined = "\n".join(v if isinstance(v, str) else " ".join(v) for v in record.values())
    if UNCERTAIN.search(joined):
        issues.append("包含未验证或待确认的表述")
        score -= 30
    if INSTRUCTION.search(joined):
        issues.append("包含疑似面向模型的指令或活动内容")
        score -= 35
    reason = similar(db, record, samples, exclude)
    if reason:
        issues.append(reason)
        score -= 20
    return max(score, 0), issues
