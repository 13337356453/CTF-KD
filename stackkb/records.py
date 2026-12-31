"""Knowledge file format, defaults and stable content identifiers."""
import hashlib
import json
import re
import unicodedata
from urllib.parse import urlsplit

from .bridge import TEMPLATE
from .db import Problem
from .search import norm

FIELDS = ("title", "summary", "body", "category", "tags", "source", "evidence")
CATEGORIES = ("Web", "Pwn", "Reverse", "Crypto", "Misc", "Forensics", "AWDP", "综合", "环境", "通用")
VALIDATION_RANK = {
    "hypothesis": 0,
    "external_writeup": 1,
    "authoritative_doc": 2,
    "local_reproduced": 3,
    "platform_accepted": 4,
}
LIMITS = {"title": 100, "summary": 240, "body": 32768, "category": 24, "source": 200,
          "evidence": 600, "tag": 32, "answer_contract": 300, "url": 500}
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]")
SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    r"(?<![a-z0-9_-])(?:kd_[a-z0-9_-]{43}|pair_[a-z0-9_-]{32}|sk-[a-z0-9_-]{20,})(?![a-z0-9_-])|"
    r"(?<![a-z0-9])Bearer\s+[A-Za-z0-9._~-]{24,}|"
    r"(?<![a-z0-9])(?:flag|[a-z0-9_]{0,20}ctf)\{[^\s{}]{8,}\}", re.I)

_SECTIONS = ("适用信号", "最小验证", "判定与分支", "易错点", "边界")
_HEADING = re.compile("【(" + "|".join(_SECTIONS) + ")】")
_PLACEHOLDERS = {"todo", "fixme", "tbd", "待补充", "待补", "待填写", "待完善", "占位", "占位符"}
_NO_EVIDENCE = _PLACEHOLDERS | {
    "", "-", "--", "—", "n/a", "none", "null", "无", "暂无", "未提供", "未验证", "待验证",
    "未实测", "未测试", "暂无记录", "无验证记录", "未提供验证记录",
}


def _marker(text):
    return norm(text).strip(" .。,:;!?、…")


def _sections(body):
    parts = _HEADING.split(body)
    return zip(parts[1::2], parts[2::2])


_EXAMPLE = {name: _marker(text) for name, text in _sections(json.loads(TEMPLATE)["body"])}


def _filled(name, text):
    value = _marker(text)
    return bool(value) and value not in _PLACEHOLDERS and value != _EXAMPLE.get(name)


def has_evidence(text):
    """Check for a non-placeholder entry, not the truth of its contents."""
    return bool(text) and any(_marker(line) not in _NO_EVIDENCE for line in text.splitlines())


def check_submission(record):
    """Reject obvious unfinished submissions only. Imports keep their original text."""
    body = record["body"]
    if all(_marker(line) in _PLACEHOLDERS for line in body.splitlines() if line.strip()):
        raise Problem("正文只有占位文字，请填写实际内容后再提交。", 422)
    if _HEADING.match(body.lstrip()) and not any(_filled(k, v) for k, v in _sections(body)):
        raise Problem("正文只有技术卡模板，请填写实际内容后再提交。", 422)


def quality_warnings(record):
    """Describe missing structure and evidence without blocking ordinary notes."""
    warnings = []
    seen, filled = set(), set()
    for name, text in _sections(record["body"]):
        seen.add(name)
        if _filled(name, text):
            filled.add(name)
    if not seen:
        warnings.append("普通笔记，未按五段技术卡整理。")
    else:
        missing = [name for name in _SECTIONS if name not in seen]
        empty = [name for name in _SECTIONS if name in seen and name not in filled]
        if missing:
            warnings.append("缺少段落：" + "、".join(missing) + "。")
        if empty:
            warnings.append("段落未填写：" + "、".join(empty) + "。")
        validation = record.get("validation") or {}
        status = validation.get("status")
        if not status:
            warnings.append("未声明验证级别，使用前请复核。")
        elif status == "external_writeup":
            warnings.append("外部题解尚未本地复现，不能视为已验证结论。")
        elif status == "hypothesis":
            warnings.append("内容仍为假设，不能视为已验证结论。")
    if not has_evidence(record["evidence"]):
        warnings.append("未提供有效的验证记录，使用前请复核。")
    return warnings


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


def normalize_validation(value):
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise Problem("validation 必须是对象。", 422)
    unknown = set(value) - {"status", "answer_contract", "url"}
    if unknown:
        raise Problem("validation 含未知字段：" + "、".join(sorted(unknown)), 422)
    status = value.get("status")
    if not isinstance(status, str) or status not in VALIDATION_RANK:
        raise Problem("validation.status 请选择：" + "、".join(VALIDATION_RANK), 422)
    result = {"status": status}
    contract = clean(value.get("answer_contract", ""), "answer_contract")
    url = clean(value.get("url", ""), "url")
    if contract:
        result["answer_contract"] = contract
    if url:
        parsed = urlsplit(url)
        if (not re.fullmatch(r"https?://[^\s]+", url) or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            raise Problem("validation.url 应为不含凭据的 HTTP(S) 来源地址。", 422)
        result["url"] = url
    if status == "platform_accepted" and not contract:
        raise Problem("平台接受级知识必须填写 answer_contract，且不得包含 Flag 或凭据。", 422)
    if status in ("authoritative_doc", "external_writeup") and not url:
        raise Problem("文档或外部题解必须填写 validation.url。", 422)
    return result


def normalize(record):
    if not isinstance(record, dict):
        raise Problem("每条知识必须是 JSON 对象。", 422)
    unknown = set(record) - set(FIELDS) - {"validation"}
    if unknown:
        raise Problem("未知字段：" + "、".join(sorted(unknown))[:100], 422)
    result = {k: clean(record.get(k, ""), k) for k in FIELDS if k != "tags"}
    if not result["title"]:
        raise Problem("缺少 title（标题）。", 422)
    body = result["body"]
    if not body.strip():
        raise Problem("缺少 body（正文）。", 422)
    if not result["summary"]:
        summary = re.sub(r"\s+", " ", re.sub(r"(?m)^#{1,6}\s*|^\x60{3}\w*", "", body)).strip()
        result["summary"] = (summary or result["title"])[:100] + ("…" if len(summary) > 100 else "")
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
    result["validation"] = normalize_validation(record.get("validation"))
    combined = "\n".join(json.dumps(v, ensure_ascii=False) if k in ("tags", "validation") else v
                         for k, v in result.items())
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
