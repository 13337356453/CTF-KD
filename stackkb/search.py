"""Small, deterministic inverted index; no FTS extension or dictionary required."""
import math
import re
import unicodedata
from collections import Counter
from heapq import nlargest

from .db import Problem

HAN = r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]"
CJK = re.compile("(" + HAN + "+)")
WORD = re.compile(r"[^\W_]+(?:_[^\W_]+)*|[^\s\w]{1,8}", re.UNICODE)
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
SPACE = re.compile(r"\s+")
MIXED_GAP = re.compile(r"(?<=[a-z0-9]) ?(?=" + HAN + r")|(?<=" + HAN + r") ?(?=[a-z0-9])")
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


def _literal_pattern(phrase):
    """Compile only the query. Normalized fields have single spaces, never newlines."""
    parts = MIXED_GAP.split(phrase)
    if len(parts) == 1:
        return None, phrase
    # Only a horizontal space is optional. A newline in flat separates fields.
    # The longest fixed part is a necessary condition for the SQL fallback.
    return re.compile(" ?".join(map(re.escape, parts))), max(parts, key=len)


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


def build(record, observations=()):
    words = {}
    fields = [(record["title"], 13), (" ".join(record["tags"]), 11),
              (record["category"], 8), (record["summary"], 7),
              (record["source"], 3), (record["evidence"], 5), (record["body"], 3.5)]
    validation = record.get("validation") or {}
    if validation.get("answer_contract"):
        fields.append((validation["answer_contract"], 6))
    # Separate fields to avoid cross-field phrase matches.
    flat = [norm(text) for text, _ in fields]
    # Treat follow-up evidence as a single field for scoring. Repeated
    # observations must not multiply the weight of the original note.
    if observations:
        fields.append(("\n".join(item["evidence"] for item in observations), 5))
        fields.append(("\n".join(item["source"] for item in observations), 3))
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
    for item in observations:
        flat.extend((norm(item["evidence"]), norm(item["source"])))
    return words, "\n".join(flat)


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


def _intent_weights(phrase, terms):
    """For short 'context + how to + request' questions, require request evidence."""
    match = re.search(r"\S\s*(?:怎么|如何|怎样)\s*(" + HAN + r"{4,16})[?!。]*$", phrase)
    if not match:
        return {}
    request = match[1].rstrip("呢啊呀吗")
    words, direct, _ = query_terms(request)
    if len(direct) < 3 or not direct.issubset(terms):
        return {}
    # Two overlapping bigrams, a specific final object, or a known synonym.
    # This keeps context-only hits and isolated verbs out of the small preview.
    return {word: 2 if word == request[-2:] or word not in direct else 1
            for word in words if word not in NOISE and word not in DIAGNOSTIC}


def _rerank(db, phrase, pattern, scope, bound, scores, exact):
    # Use the compact title index independently of the bounded body shortlist.
    # Verify spacing after lookup: "a b" and "ab" share a key, not a title.
    titles = set()
    sql = "SELECT e.id,e.title_key FROM notes e WHERE replace(e.title_key,' ','')=? AND " + scope
    for rid, title in db.execute(sql, (phrase.replace(" ", ""),) + bound):
        if title == phrase or (pattern and pattern.fullmatch(title)):
            titles.add(rid)

    top = nlargest(180, (rid for rid in scores if rid not in titles), key=scores.get)
    if top:
        marks = ",".join("?" for _ in top)
        for rid, title, flat in db.execute(
                "SELECT id,title_key,flat FROM notes WHERE id IN (" + marks + ")", top):
            if phrase in title or (pattern and pattern.search(title)):
                scores[rid] = scores[rid] * 2.5 + 45
            elif phrase in flat or (pattern and pattern.search(flat)):
                scores[rid] = scores[rid] * 1.55 + 25
            else:
                continue
            exact.add(rid)
    if titles:
        # Even heavily tagged partial matches should not outrank a full title.
        best = max(scores.values(), default=0)
        for rid in titles:
            base = scores.get(rid, 0)
            scores[rid] = max(base * 4 + 120, best + base + 1)
        exact.update(titles)


def match(db, query, concise=False, subset=None):
    """Return {note id: relevance}. All SQL parameters stay bound, even code."""
    if not isinstance(query, str) or len(query) > MAX_QUERY:
        raise Problem("搜索词最多 %d 个字符。" % MAX_QUERY)
    phrase = norm(query)
    if not phrase:
        return None
    # The optional subquery is built from fixed clauses in store.filters.
    if subset is None:
        scope, bound = "1", ()
    else:
        scope, bound = "e.id IN (" + subset[0] + ")", subset[1]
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
        # A full-library query only needs the term index until re-ranking.
        if subset is None:
            n = db.execute("SELECT count(*) FROM notes").fetchone()[0]
            df = dict(db.execute("SELECT term,count(*) FROM postings WHERE term IN (" +
                                 marks + ") GROUP BY term", tuple(terms)))
        else:
            n = db.execute("SELECT count(*) FROM notes e WHERE " + scope, bound).fetchone()[0]
            df = dict(db.execute("SELECT p.term,count(*) FROM postings p CROSS JOIN notes e ON e.id=p.rid "
                                 "WHERE p.term IN (" + marks + ") AND " + scope + " GROUP BY p.term",
                                 tuple(terms) + bound))
        # If an explicit term already identifies a small set, an expanded
        # synonym shared by most of the corpus adds cost and noise. Never
        # drop the user's own words or remove an alias-only match path.
        if concise and n >= 100 and any(0 < df.get(w, 0) * 10 < n for w in primary):
            terms = {w: v for w, v in terms.items() if w in original or df.get(w, 0) * 2 < n}
        focus = _intent_weights(phrase, terms) if concise and "\n" not in query else {}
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
            args.extend([word, round(value * idf, 4), int(direct), int(useful), anchor,
                         concept, int(specific), focus.get(word, 0)])
        values = ",".join("(?,?,?,?,?,?,?,?)" for _ in terms)
        coverage = "count(DISTINCT q.concept)" if concepts else "0"
        # For a subset, restrict the postings directly by its note IDs.
        post_scope = "1" if subset is None else "p.rid IN (" + subset[0] + ")"
        sql = """WITH q(term,w,is_main,useful,anchor,concept,specific,focus) AS (VALUES %s)
                 SELECT p.rid,sum(p.weight*q.w),sum(q.is_main),max(q.anchor*p.weight)*max(q.specific),%s
                 FROM q CROSS JOIN postings p ON p.term=q.term
                 WHERE %s GROUP BY p.rid HAVING max(q.useful)>0""" % (values, coverage, post_scope)
        if focus:
            sql += " AND sum(q.focus)>=2"
        for rid, score, hits, anchor, families in db.execute(sql, tuple(args) + bound):
            scores[rid] = score
            covered[rid] = max(hits, families)
            anchors[rid] = anchor
    # A literal not present as a whole term (partial identifier, punctuation, etc.)
    # still works. Avoid a corpus scan for common queries that hit the index.
    pattern, fragment = _literal_pattern(phrase)
    if not scores or not any(word in df and terms.get(word, 0) >= .4 for word in original):
        columns = "e.id,e.flat" if pattern else "e.id"
        sql = "SELECT " + columns + " FROM notes e WHERE " + scope + " AND instr(e.flat,?)>0"
        for r in db.execute(sql, bound + (fragment,)):
            if pattern and not pattern.search(r[1]):
                continue
            scores[r[0]] = scores.get(r[0], 0) + 20
            exact.add(r[0])
    for rid in scores:
        scores[rid] *= 1 + min(8, covered[rid]) * .25
    _rerank(db, phrase, pattern, scope, bound, scores, exact)
    if not scores:
        return scores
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
