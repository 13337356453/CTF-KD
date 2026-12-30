"""Small, deterministic inverted index; no FTS extension or dictionary required."""
import math
import re
import unicodedata
from collections import Counter

from .db import Problem

HAN = r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]"
CJK = re.compile("(" + HAN + "+)")
WORD = re.compile(r"[^\W_]+(?:_[^\W_]+)*|[^\s\w]{1,8}", re.UNICODE)
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
SPACE = re.compile(r"\s+")
MAX_QUERY = 512
MAX_TERMS = 48
# Terms expanded at query time only. Exact input always has priority.
ALIASES = (
    ("编码", "encoding", "encode", "codec"), ("解码", "decode", "decoding"),
    ("字节", "bytes", "byte"), ("字节序", "endian", "endianness"),
    ("大端", "big-endian"), ("小端", "little-endian"),
    ("压缩包", "压缩", "zip", "archive"), ("路径", "path", "filename"),
    ("时间戳", "timestamp", "epoch"), ("图片", "图像", "image"),
    ("权限", "permission", "denied"), ("依赖", "dependency", "module"),
    ("换行", "newline", "crlf"), ("乱码", "mojibake"), ("空值", "null", "none"),
    ("正则", "regex", "regexp"), ("偏移", "offset"), ("日志", "logs", "log"),
    ("字典", "dict", "dictionary"), ("超时", "timeout"), ("取证", "forensics"),
    ("结构体", "struct"), ("引用", "reference"), ("对齐", "alignment", "padding"),
    ("虚拟机", "vm", "interpreter"), ("操作码", "opcode"),
    ("变长整数", "leb128", "sleb128", "uleb128", "variable-length integer"), ("寄存器", "register"),
    ("分块", "chunked"), ("分片", "byteranges"), ("事件流", "sse"),
    ("补丁", "patch"), ("规范编码", "canonical", "deterministic"),
    ("默克尔", "merkle"), ("导频", "pilot"), ("载频", "carrier"), ("相位", "phase"),
    ("漂移", "drift"), ("解调", "demodulation", "fsk"),
    ("租约", "lease"), ("过期", "expiry", "expiration", "ttl"), ("幂等", "idempotency", "idempotent"),
    ("优先队列", "heapq"), ("队列", "queue"), ("回滚", "rollback"),
)
DIAGNOSTIC = {"报错", "异常"}
NOISE = {"怎么", "什么", "如何", "一个", "这个", "出现", "提示", "解决", "的问题", "问题",
         "后的", "中的", "的是", "的时", "错误", "the", "is", "of", "in", "to", "and", "a", "error",
         "what", "does", "mean", "how", "do", "why", "can", "my", "we", "it",
         "from", "as", "on", "at", "for", "this", "an", "with", "by", "or", "import"}


def norm(text):
    return SPACE.sub(" ", unicodedata.normalize("NFKC", text).casefold()).strip()


def tokens(text, query=False):
    """Return (term, relative weight). Preserve symbols, camel & snake identifiers."""
    for i, piece in enumerate(CJK.split(unicodedata.normalize("NFKC", text))):
        if i % 2:
            if not query or len(piece) == 1:
                for ch in piece:
                    yield ch, .55
            for k in range(1, len(piece)):
                yield piece[k - 1:k + 1], 1.0
            continue
        for match in WORD.finditer(piece):
            value = match.group()
            if value[0].isalnum():
                if len(value) <= 100:
                    yield value.casefold(), 1.0 if len(value) > 1 else .45
                parts = CAMEL.sub("_", value).split("_")
                if len(parts) > 1:
                    for part in parts:
                        if 1 < len(part) <= 100:
                            yield part.casefold(), .64
            else:
                yield ":" + value, .32 if len(value) > 1 else .10
                if len(value) > 1 and not query:
                    for ch in set(value):
                        yield ":" + ch, .10


def build(record):
    words = {}
    fields = [(record["title"], 13), (" ".join(record["tags"]), 11),
              (record["category"], 8), (record["summary"], 7),
              (record["source"], 3), (record["evidence"], 5), (record["body"], 3.5)]
    for text, field_weight in fields:
        counts = Counter()
        base = {}
        for term, value in tokens(text):
            if term not in words and term not in base and len(words) + len(base) >= 8192:
                continue
            counts[term] += 1
            base[term] = max(value, base.get(term, 0))
        for term, value in base.items():
            score = field_weight * (.5 + .5 * value) * (1 + .13 * math.log(min(8, counts[term])))
            words[term] = round(words.get(term, 0) + score, 2)
    # Separate fields to avoid cross-field phrase matches.
    return words, "\n".join(norm(field[0]) for field in fields)


def query_terms(text):
    raw = {}
    for term, value in tokens(text, True):
        if term in NOISE:
            value *= .18
        elif term in DIAGNOSTIC:
            value *= .7
        elif term.endswith(("error", "exception", "warning")) and term.isascii():
            value *= 1.65
        elif len(term) >= 4 and term.isascii() and re.search("[a-z]", term) and re.search(r"[0-9_]", term):
            # Mixed identifiers (e.g. RFC numbers and APIs) beat generic prose.
            value *= 1.35
        raw[term] = max(raw.get(term, 0), value)
    # Keep punctuation useful for code, but do not return every note with a period.
    lexical = any(not k.startswith(":") for k in raw)
    if lexical and any(v >= .4 for v in raw.values()):
        raw = {k: v for k, v in raw.items() if v >= .15}
    # The exception message is usually on the last line, after many frame names.
    tail = set()
    if len(raw) > MAX_TERMS and "\n" in text:
        tail = {term for term, weight in tokens(text.rstrip().split("\n")[-1], True) if weight >= .6}
    order = sorted(raw, key=lambda t: (t in tail, raw[t]), reverse=True)
    terms = {word: raw[word] for word in order[:MAX_TERMS]}
    folded = norm(text)
    compounds = " " + re.sub("[^a-z0-9]+", " ", folded) + " "

    def present(alias):
        if "-" in alias:
            return " " + alias.replace("-", " ") + " " in compounds
        return alias in folded if CJK.search(alias) else alias in raw

    concepts = {}
    for number, group in enumerate(ALIASES, 1):
        if not any(present(alias) for alias in group):
            continue
        for alias in group:
            # A multi-word synonym may trigger the group but should not
            # inject very broad terms such as "length" into a precise query.
            if " " in alias:
                continue
            for word, value in tokens(alias, True):
                if word not in terms and len(terms) < MAX_TERMS and value >= .45:
                    terms[word] = value * .50
                if word in terms:
                    concepts.setdefault(word, number)
    return terms, set(raw), concepts


def match(db, query, stage, concise=False, subset=None):
    """Return {edition id: relevance}. All SQL parameters stay bound, even code."""
    if not isinstance(query, str) or len(query) > MAX_QUERY:
        raise Problem("搜索词最多 %d 个字符。" % MAX_QUERY)
    phrase = norm(query)
    if not phrase:
        return None
    # The optional subquery is built from fixed clauses in store.filters.
    # Use the same visible editions for candidate selection and scoring.
    if subset is None:
        scope, bound = "e.stage=?", (stage,)
    else:
        scope, bound = "e.rid IN (" + subset[0] + ")", subset[1]
    terms, original, concepts = query_terms(query)
    scores = {}
    covered = Counter()
    anchors = {}
    exact = set()
    primary = {word for word in original
               if terms.get(word, 0) >= .6 and len(word) >= 2 and word not in DIAGNOSTIC}
    df = {}
    if terms:
        marks = ",".join("?" for _ in terms)
        # Keep the index-only path when the published set is the whole DB.
        all_live = (stage == "live" and subset is None and
                    not db.execute("SELECT 1 FROM editions WHERE stage='pending' LIMIT 1").fetchone())
        if all_live:
            n = db.execute("SELECT count(*) FROM editions").fetchone()[0]
            df = dict(db.execute("SELECT term,count(*) FROM postings WHERE term IN (" +
                                 marks + ") GROUP BY term", tuple(terms)))
        else:
            n = db.execute("SELECT count(*) FROM editions e WHERE " + scope, bound).fetchone()[0]
            df = dict(db.execute("SELECT p.term,count(*) FROM postings p CROSS JOIN editions e ON e.rid=p.rid "
                                 "WHERE p.term IN (" + marks + ") AND " + scope + " GROUP BY p.term",
                                 tuple(terms) + bound))
        # If an explicit term already identifies a small set, an expanded
        # synonym shared by most of the corpus adds cost and noise. Never
        # drop the user's own words or remove an alias-only match path.
        if concise and n >= 100 and any(0 < df.get(w, 0) * 10 < n for w in primary):
            terms = {w: v for w, v in terms.items() if w in original or df.get(w, 0) * 2 < n}
        args = []
        meaningful = any(value >= .4 for value in terms.values())
        for i, (word, value) in enumerate(terms.items(), 1):
            idf = 1 + math.log((n + 1) / (1 + df.get(word, 0)))
            useful = not meaningful or (not word.startswith(":") and word not in NOISE
                                        and word not in DIAGNOSTIC)
            # Distinguish a strong match in a title/tag from a coincidental
            # single-character or body-only hit in a multi-concept question.
            direct = word in original and value >= .4
            anchor = 1 if word in primary else 0
            if word not in original:
                anchor = .45  # Require much stronger field support for aliases.
            # A common title word alone is weak evidence on a large corpus.
            specific = useful and value >= .4 and (n < 100 or df.get(word, 0) * 10 < n)
            # Each active synonym family counts once, not once per translated
            # bigram. Unrelated original terms receive distinct negative IDs.
            concept = concepts.get(word, -i if direct else None)
            args.extend([word, round(value * idf, 4), int(direct), int(useful), anchor, concept, int(specific)])
        values = ",".join("(?,?,?,?,?,?,?)" for _ in terms)
        coverage = "count(DISTINCT q.concept)" if concepts else "0"
        # SQLite may otherwise walk *every* edition for each input word
        # before looking up its postings. Fix the loop order: short query,
        # matching postings, then the corresponding edition row by rowid.
        sql = """WITH q(term,w,is_main,useful,anchor,concept,specific) AS (VALUES %s)
                 SELECT p.rid,sum(p.weight*q.w),sum(q.is_main),max(q.anchor*p.weight)*max(q.specific),%s
                 FROM q CROSS JOIN postings p ON p.term=q.term
                 CROSS JOIN editions e ON e.rid=p.rid
                 WHERE %s GROUP BY p.rid HAVING max(q.useful)>0""" % (values, coverage, scope)
        for rid, score, hits, anchor, families in db.execute(sql, tuple(args) + bound):
            scores[rid] = score
            covered[rid] = max(hits, families)
            anchors[rid] = anchor
    # A literal not present as a whole term (partial identifier, punctuation, etc.)
    # still works. Avoid a corpus scan for common queries that hit the index.
    if not scores or not any(word in df and terms.get(word, 0) >= .4 for word in original):
        for r in db.execute("SELECT e.rid FROM editions e WHERE " + scope + " AND instr(e.flat,?)>0",
                            bound + (phrase,)):
            scores[r[0]] = scores.get(r[0], 0) + 20
            exact.add(r[0])
    if not scores:
        return scores
    for rid in scores:
        scores[rid] *= 1 + min(8, covered[rid]) * .25
    # Re-rank only the leading candidates by literal match; avoid reading the body
    # for the entire collection on queries like "Python".
    top = sorted(scores, key=scores.get, reverse=True)[:180]
    marks = ",".join("?" for _ in top)
    for rid, title, flat in db.execute(
            "SELECT rid,title_key,flat FROM editions WHERE rid IN (" + marks + ")", top):
        if phrase in flat:
            exact.add(rid)
        if title == phrase:
            scores[rid] = scores[rid] * 4 + 120
        elif phrase in title:
            scores[rid] = scores[rid] * 2.5 + 45
        elif phrase in flat:
            scores[rid] = scores[rid] * 1.55 + 25
    # Token clients spend context on every hit. When a query has many terms,
    # reject isolated weak overlaps. Keep the web UI broader for exploration.
    if concise and len(primary) >= 4:
        minimum = 3 if len(primary) >= 8 else 2
        scores = {rid: score for rid, score in scores.items()
                  if rid in exact or covered[rid] >= minimum or anchors.get(rid, 0) >= 11}
        if not scores:
            return scores
        if any(covered[rid] >= 2 for rid in scores):
            # A single title hit is a fallback, not a strong multi-term answer.
            for rid in scores:
                if covered[rid] < 2 and rid not in exact:
                    scores[rid] *= .65
    # A single common bigram ("文件") or identifier component ("decode")
    # should not fill the remaining summary slots after a strong compound hit.
    if max((covered[rid] for rid in scores), default=0) >= 2:
        best = max(scores.values())
        scores = {rid: score for rid, score in scores.items()
                  if rid in exact or score >= best * .09 or
                  (covered[rid] >= 2 and (not concise or score >= best * .025))}
        if concise and covered[max(scores, key=scores.get)] >= 3:
            # e.g. "导频 四进制": don't pad the summary with an unrelated
            # "二进制" page if the leading page covers the whole question.
            scores = {rid: score for rid, score in scores.items()
                      if rid in exact or covered[rid] >= 3 or score >= best * .22}
    return scores
