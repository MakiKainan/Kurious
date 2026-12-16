"""P3 retrieval: person-only Wikipedia search, top-5 ranking, article text, Wikidata facts, Q&A chunks.

All functions block; the caller runs them in threads. HTTP + sqlite cache come from wiki.py's shared client.
"""
import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import rerank
import wiki
from wiki_common import add_flags

PERSON_FILTER = ' hastemplate:"Birth date|Birth date and age|Death date and age"'
# (query suffix, ranking profile, limit), run in parallel:
# - template filter, relevance order: the main source of people
# - template filter, fame order: the first one alone misses Cristiano Ronaldo for "football portugal" (national-team
#   pages fill the slots); the reranker throws out this profile's off-topic famous people
# - plain top 5: a spoken name of someone without date templates (ancient people: Julius Caesar, Cleopatra)
SEARCHES = ((PERSON_FILTER, "", 20), (PERSON_FILTER, "popular_inclinks_pv", 20), ("", "", 5))
W_REL, W_COV, W_FAME, W_NAME = 0.40, 0.25, 0.35, 1.0  # FR-9: no obviousness penalty, fame weighted up
NEAR_NAME = 0.3  # every spoken word is in the title ("einstein" -> Albert Einstein)
WIKIDATA = "https://www.wikidata.org/w/api.php"
_GENDER = {"Q6581097": "male", "Q6581072": "female", "Q2449503": "male", "Q1052281": "female"}
_TAIL = re.compile(r"\n(See also|Notes|Footnotes|References|Further reading|External links|Bibliography|Sources)\n")
_STOP = set("what where when who whom why how did does do was were are is the and you your his her him she they "
            "about with that this have has had for from tell any".split())


def _client():
    return wiki._client()


_Q = {"action": "query", "format": "json", "formatversion": "2"}
_DETAILS = {
    **_Q, "prop": "extracts|pageimages|pageviews|description|categories|pageprops|info",
    "exintro": 1, "explaintext": 1, "exlimit": "max", "piprop": "thumbnail", "pithumbsize": 400,
    "clshow": "!hidden", "cllimit": "max", "ppprop": "disambiguation",
}
# pages per details request. ~40 ids -> 8 parallel requests (= the client's 8 pooled connections).
# Measured find_people median: batch 20 -> 2.5 s, 10 -> 1.6 s, 5 -> 1.3 s (fewer pageviews/categories continuations)
BATCH = 5
_pool = ThreadPoolExecutor(8)


def _search(q, suffix, profile, limit):
    """Page ids in search order. list=search alone is ~0.4 s; with props attached it was ~1.2 s plus continuations."""
    params = {**_Q, "list": "search", "srsearch": q + suffix, "srlimit": limit, "srprop": ""}
    if profile:
        params["srqiprofile"] = profile
    return [h["pageid"] for h in _client()._get(params)[0].get("query", {}).get("search", [])]


def _details(pageids):
    # same continuation merge as wiki.WikiClient._search (pageviews and categories paginate)
    pages, extra = {}, {}
    for _ in range(4):
        data, _src = _client()._get({**_DETAILS, "pageids": "|".join(map(str, pageids)), **extra})
        for p in data.get("query", {}).get("pages", []):
            m = pages.setdefault(p["pageid"], {})
            for k, v in p.items():
                if isinstance(v, list):
                    m.setdefault(k, []).extend(v)
                elif isinstance(v, dict):
                    m.setdefault(k, {}).update(v)
                else:
                    m[k] = v
        extra = data.get("continue")
        if not extra:
            break
    return list(pages.values())


def _candidate(p, rank, q):
    """Same dict shape as wiki.py candidates, so rerank.py works on it unchanged."""
    return add_flags({
        "pageid": p["pageid"], "title": p["title"],
        "extract": p.get("extract", ""), "description": p.get("description", ""),
        "thumbnail": (p.get("thumbnail") or {}).get("source"),
        "views": sum(v or 0 for v in (p.get("pageviews") or {}).values()),
        "length": p.get("length", 0),
        "categories": [x["title"] for x in p.get("categories", [])],
        "rank": rank, "matched_by": [q],
    }, "disambiguation" in (p.get("pageprops") or {}))


def find_people(words):
    """Person candidates (wiki.py candidate dicts) for spoken keywords or a spoken name, best search rank first."""
    if not words:
        return []
    q = " ".join(words)
    rank = {}
    for ids in _pool.map(lambda s: _search(q, *s), SEARCHES):
        for i, pid in enumerate(ids):
            rank[pid] = min(rank.get(pid, i), i)
    ids = list(rank)
    pages = [p for batch in _pool.map(_details, [ids[i:i + BATCH] for i in range(0, len(ids), BATCH)]) for p in batch]
    people = [c for c in (_candidate(p, rank[p["pageid"]], q) for p in pages if "missing" not in p) if c["is_person"]]
    return sorted(people, key=lambda c: c["rank"])


def _name_tokens(title):
    return rerank._tokens(re.sub(r"\s*\(.*\)$", "", title))


def name_match(words, c):
    """1.0 if the words are the title's name, NEAR_NAME if all of them are in it, else 0."""
    said, title = rerank._tokens(" ".join(words)), _name_tokens(c["title"])
    if not said:
        return 0.0
    if sorted(said) == sorted(title):
        return 1.0
    return NEAR_NAME if set(said) <= set(title) else 0.0


def _url(title):
    return "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))


def top_people(words, candidates, k=5, embed=None):
    """Top k as {pageid, title, description, thumbnail, url, extract, score}. A spoken name always makes the list."""
    ranked, _ = rerank.rerank(words, candidates, embed)
    for c in ranked:
        p = c["parts"]
        c["score"] = W_REL * p["rel"] + W_COV * p["cov"] + W_FAME * p["int"] + W_NAME * name_match(words, c)
    kept = {c["pageid"] for c in ranked}
    for c in candidates:  # FR-8: a named person rerank dropped as noise (e.g. "obscure person") comes back
        if c["pageid"] not in kept and name_match(words, c):
            ranked.append(dict(c, score=W_NAME * name_match(words, c) + W_FAME * rerank.interest(c)))
    ranked.sort(key=lambda c: -c["score"])
    return [{"pageid": c["pageid"], "title": c["title"], "description": c.get("description") or "",
             "thumbnail": c.get("thumbnail"), "url": _url(c["title"]), "extract": c.get("extract") or "",
             "score": round(float(c["score"]), 4)} for c in ranked[:k]]


def _page(pageid, **params):
    data, _ = _client()._get({"action": "query", "format": "json", "formatversion": "2", "pageids": pageid, **params})
    return data["query"]["pages"][0]


def article_text(pageid):
    """Full plain-text article (sqlite-cached by wiki.py's client)."""
    return _page(pageid, prop="extracts", explaintext=1, exsectionformat="plain").get("extract", "")


_LINK = re.compile(r"\[\[([^\[\]|#]+)(?:#[^\[\]|]*)?(?:\|([^\[\]]*))?\]\]")  # [[Target#section|shown text]]


def links(pageid):
    """{phrase (lowercase): target title} for every article link in the page's wikitext, keyed by both
    the target title and the text shown in the article ("[[Proclamation of Indonesian Independence|proclaimed]]")."""
    page = _page(pageid, prop="revisions", rvprop="content", rvslots="main")
    wikitext = page.get("revisions", [{}])[0].get("slots", {}).get("main", {}).get("content", "")
    out = {}
    for target, shown in _LINK.findall(wikitext):
        target = target.strip()
        # shortcut: any colon counts as a namespace (File:, Category:, wikt:), so titles like "Star Wars: …" are skipped
        if ":" in target or not target or target[0].isdigit() or target == page.get("title"):
            continue
        for phrase in (re.sub(r"\s*\(.*\)$", "", target), shown):
            phrase = " ".join(phrase.split()).lower()
            if len(phrase) >= 3:
                out.setdefault(phrase, target)
    return out


def _mentions_phrase(phrase, text):
    """Where text mentions the linked phrase, or -1. A one-word phrase must be a capitalised name mid-sentence
    ("in Jakarta"), so common words the article happens to link ("independence", "army") don't count."""
    for m in re.finditer(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text, re.I):
        if " " in phrase or (m.group()[0].isupper() and not re.search(r"(^|[.!?]\s+)$", text[:m.start()])):
            return m.start()
    return -1


def related(pageid, text):
    """Card for the Wikipedia article that text (the person's answer) mentions, from the links in the person's
    own article, so it is never made up: {title, description, extract, thumbnail, url}, or None.
    The first mention wins (answers lead with the answer: "born in Surabaya" before "civil engineering");
    at the same spot the longer phrase wins ("Surrender of Japan" over "Japan")."""
    hits = [(pos, -len(p), target) for p, target in links(pageid).items()
            if (pos := _mentions_phrase(p, text)) >= 0]
    seen = set()
    for _, _, target in sorted(hits):
        if target in seen:
            continue
        if len(seen) == 3:  # a missing or disambiguation page: try the next, at most 3
            break
        seen.add(target)
        data, _ = _client()._get({**_Q, "titles": target, "redirects": 1, "prop": "extracts|pageimages|description|pageprops",
                                  "exintro": 1, "explaintext": 1, "exsentences": 2, "piprop": "thumbnail",
                                  "pithumbsize": 200, "pilicense": "any", "ppprop": "disambiguation"})  # any: film posters are non-free
        p = data.get("query", {}).get("pages", [{}])[0]
        if p.get("missing") or "disambiguation" in p.get("pageprops", {}) or p.get("title") is None:
            continue
        return {"title": p["title"], "description": p.get("description") or "", "extract": p.get("extract") or "",
                "thumbnail": (p.get("thumbnail") or {}).get("source"), "url": _url(p["title"])}
    return None


def _wikidata(**params):
    # ponytail: wiki.WikiClient._get is hard-wired to the Wikipedia URL; this shares its session and sqlite
    # table, with no TTL (birth dates don't change) and no stale fallback
    c = _client()
    key = "wikidata:" + json.dumps(params, sort_keys=True)
    with c.lock:
        row = c.db.execute("SELECT v FROM cache WHERE k=?", (key,)).fetchone()
    if row:
        return json.loads(row[0])
    r = c.session.get(WIKIDATA, params={**params, "format": "json"}, timeout=5)
    r.raise_for_status()
    data = r.json()
    with c.lock:
        c.db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (key, time.time(), json.dumps(data)))
        c.db.commit()
    return data


def _start(c):
    return c.get("qualifiers", {}).get("P580", [{}])[0].get("datavalue", {}).get("value", {}).get("time", "")


def _claim(claims, prop):
    """Preferred claim, else one still in force (no end time P582); latest start time (P580) wins.

    Einstein's 7 citizenships -> United States (Switzerland and US never ended, US started later).
    """
    cs = [c for c in claims.get(prop, []) if c.get("rank") != "deprecated" and "datavalue" in c["mainsnak"]]
    best = ([c for c in cs if c.get("rank") == "preferred"]
            or [c for c in cs if "P582" not in c.get("qualifiers", {})] or cs)
    return max(best, key=_start)["mainsnak"]["datavalue"]["value"] if best else None


def _year(v):
    return int(re.match(r"[+-]?\d+", v["time"]).group()) if v else None  # "-0069-..." -> -69 (BC)


def parse_facts(claims, label):
    """claims: Wikidata entity claims; label(qid) -> English name."""
    g, cz = _claim(claims, "P21"), _claim(claims, "P27")
    return {
        "gender": _GENDER.get(g["id"]) if g else None,
        "citizenship": label(cz["id"]) if cz else None,  # ponytail: one country; return all if voice rules need them
        "born": _year(_claim(claims, "P569")),
        "died": _year(_claim(claims, "P570")),
    }


def facts(pageid):
    """{gender: male|female|None, citizenship: str|None, born: int|None, died: int|None}; years < 0 are BC."""
    qid = _page(pageid, prop="pageprops", ppprop="wikibase_item").get("pageprops", {}).get("wikibase_item")
    if not qid:
        return dict.fromkeys(("gender", "citizenship", "born", "died"))
    # one small wbgetclaims per property, in parallel: a famous person's full entity is ~1 MB (3 s for Einstein)
    props = ("P21", "P27", "P569", "P570")
    claims = dict(zip(props, _pool.map(
        lambda p: _wikidata(action="wbgetclaims", entity=qid, property=p).get("claims", {}).get(p, []), props)))

    def label(q):
        e = _wikidata(action="wbgetentities", ids=q, props="labels", languages="en")["entities"][q]
        return e.get("labels", {}).get("en", {}).get("value")
    return parse_facts(claims, label)


def passages(text, size=100):
    """Article body (no reference sections) as ~100-150 word passages of whole sentences.

    A passage starts with its section heading ("Childhood, youth and education: ..."), a cue for the matcher.
    """
    out, cur, n, head = [], [], 0, ""
    for line in _TAIL.split(text, maxsplit=1)[0].split("\n"):
        line = line.strip()
        if not line:
            continue
        if len(line.split()) <= 8 and not re.search(r"[.!?:;\"')\]]$", line):  # heading (exsectionformat=plain)
            if n >= size // 2:
                out.append(" ".join(cur))
                cur, n = [], 0
            head = line
            continue
        for sent in re.split(r"(?<=[.!?])\s+", line):
            if not cur and head:
                cur.append(head + ":")
            cur.append(sent)
            n += len(sent.split())
            if n >= size:
                out.append(" ".join(cur))
                cur, n = [], 0
    if cur:
        out.append(" ".join(cur))
    return out


_vec_cache = {}  # article text -> passage embeddings


def chunks(question, text, k=4):
    """The intro passage plus the k-1 passages closest to the question, in article order.

    Uses the MiniLM model if rerank has loaded it, else keyword overlap.
    """
    ps = passages(text)
    if len(ps) <= k:
        return ps
    if rerank._model is not None:
        if text not in _vec_cache:
            # ponytail: unbounded cache, one entry per article picked; MiniLM truncates at 128 tokens (~100 words)
            _vec_cache[text] = np.asarray(rerank._default_embed(ps))
        scores = _vec_cache[text] @ rerank._default_embed([question])[0]
    else:
        q = [t for t in rerank._tokens(question) if len(t) > 2 and t not in _STOP]
        scores = [sum(rerank._mentions(w, toks) for w in q) for toks in (set(rerank._tokens(p)) for p in ps)]
    best = sorted(range(1, len(ps)), key=lambda i: -scores[i])[: k - 1]
    return [ps[0]] + [ps[i] for i in sorted(best)]
