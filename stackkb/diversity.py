"""Conservative, read-only diversification of one ranked result window."""
import re

WINDOW = 24
MAX_BODY = 2048

# A one-character change in a value, expression or conclusion can be decisive.
# Preserve lines containing code syntax verbatim, including their indentation.
CODE = re.compile(r"[(){}\[\]_<>=`\t]")
SIGNALS = re.compile(
    r"[-+]?\d+(?:\.\d+)*|[不无未否勿禁错拒]|成功|失败|允许|开启|关闭|启用|停用|删除|保留"
    r"|\b(?:not|never|yes|no|true|false|on|off|allow|deny|accept|reject|valid|invalid)\b",
    re.IGNORECASE)


def _group(candidates, deferred):
    representatives = []
    for rid, body in candidates:
        text = " ".join(body.split())
        grams = {text[i:i + 3] for i in range(len(text) - 2)}
        for other, size, features in representatives:
            if min(len(text), size) < .8 * max(len(text), size):
                continue
            overlap = len(grams & features)
            # Jaccard similarity, with a minimum of shared, distinct trigrams.
            if overlap >= 16 and overlap >= .8 * (len(grams) + len(features) - overlap):
                deferred[rid] = other
                break
        else:
            representatives.append((rid, len(text), grams))


def rerank(db, ranked_ids, grouped=None):
    """Move near copies after distinct hits, preserving order within each set.

    Only compare with representatives, so a chain of small edits cannot group
    two dissimilar notes. Optionally record {deferred_id: representative_id}.
    """
    ids = list(ranked_ids)
    if len(ids) < 2:
        return ids
    head = ids[:WINDOW]
    marks = ",".join("?" for _ in head)
    # An extra character distinguishes a long document from a complete card.
    # A shared preamble alone should never be treated as a shared conclusion.
    rows = db.execute("SELECT id,title,substr(body,1,?) FROM notes WHERE id IN (" + marks + ")",
                      [MAX_BODY + 1] + head)
    cards = {rid: (title, body) for rid, title, body in rows if 24 <= len(body) <= MAX_BODY}
    groups = {}
    for rid in head:
        if rid not in cards:
            continue
        title, body = cards[rid]
        key = (tuple(SIGNALS.findall(title)), tuple(SIGNALS.findall(body)),
               tuple(line for line in body.splitlines() if CODE.search(line)))
        groups.setdefault(key, []).append((rid, body))
    # Avoid building trigram sets for cards without a plausible peer.
    deferred = {}
    for candidates in groups.values():
        if len(candidates) > 1:
            _group(candidates, deferred)
    if grouped is not None:
        grouped.update(deferred)
    return sorted(head, key=deferred.__contains__) + ids[WINDOW:]
