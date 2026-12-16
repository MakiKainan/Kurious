"""Offline tests always run (fake Wikipedia client, fake embeddings); live tests run when Wikipedia is reachable."""
import sys
import time

import people
from tests.test_rerank import cand, fake_embed

KEYS = {"pageid", "title", "description", "thumbnail", "url", "extract", "score"}


class FakeClient:
    """Answers list=search from `hits` (keyed by profile) and pageids= from `pages`, with one continuation."""

    def __init__(self, hits, pages):
        self.hits, self.pages, self.calls = hits, pages, []

    def _get(self, params):
        self.calls.append(params)
        if params.get("list") == "search":
            key = params.get("srqiprofile", "") or ("plain" if "hastemplate" not in params["srsearch"] else "")
            return {"query": {"search": [{"pageid": i} for i in self.hits.get(key, [])]}}, "net"
        ids = [int(i) for i in str(params["pageids"]).split("|")]
        if params.get("prop") == "pageprops":
            return {"query": {"pages": [{"pageid": ids[0]}]}}, "net"
        if "clcontinue" not in params:  # first half: everything but categories, then continue
            pages = [{k: v for k, v in self.pages[i].items() if k != "categories"} for i in ids]
            return {"query": {"pages": pages}, "continue": {"clcontinue": "x"}}, "net"
        return {"query": {"pages": [{"pageid": i, "categories": self.pages[i].get("categories", [])} for i in ids]}}, "net"


def page(pid, title, person=True, views=100_000):
    return {"pageid": pid, "title": title, "extract": f"{title} intro.", "length": 30_000,
            "pageviews": {"2026-12-01": views}, "thumbnail": {"source": f"http://img/{pid}"},
            "categories": [{"title": "Category:1950 births"}] if person else [{"title": "Category:Football teams"}]}


def test_find_people():
    pages = {1: page(1, "Cristiano Ronaldo"), 2: page(2, "Portugal national football team", person=False),
             3: page(3, "Luis Figo"), 4: page(4, "Eusebio"), 5: page(5, "Jose Mourinho"), 6: page(6, "Pepe"),
             7: page(7, "Nani")}
    fake = FakeClient({"": [2, 3, 4, 5, 6, 7], "popular_inclinks_pv": [1, 3], "plain": [2]}, pages)
    people._client = lambda: fake
    out = people.find_people(["football", "portugal"])
    assert [c["title"] for c in out] == ["Cristiano Ronaldo", "Luis Figo", "Eusebio", "Jose Mourinho", "Pepe", "Nani"]
    ronaldo = out[0]
    assert ronaldo["is_person"] and ronaldo["views"] == 100_000 and ronaldo["thumbnail"] == "http://img/1"
    assert ronaldo["rank"] == 0 and ronaldo["matched_by"] == ["football portugal"]
    searches = [c for c in fake.calls if c.get("list") == "search"]
    assert len(searches) == 3 and sum("hastemplate:" in c["srsearch"] for c in searches) == 2
    detail_calls = [c for c in fake.calls if "pageids" in c and "clcontinue" not in c]
    assert len(detail_calls) == 2 and all(len(c["pageids"].split("|")) <= people.BATCH for c in detail_calls)
    assert people.find_people([]) == []


def test_name_match():
    assert people.name_match(["albert", "einstein"], cand(1, "Albert Einstein")) == 1.0
    assert people.name_match(["einstein"], cand(1, "Albert Einstein")) == people.NEAR_NAME
    assert people.name_match(["julius", "caesar"], cand(1, "Julius Caesar (cricketer)")) == 1.0
    assert people.name_match(["pele"], cand(1, "Pelé")) == 1.0
    assert people.name_match(["apple", "computer"], cand(1, "Steve Jobs")) == 0.0


def test_top_people():
    words = ["albert", "einstein"]
    exact = cand(1, "Albert Einstein", is_person=True, views=40_000)
    famous = cand(2, "Stephen Hawking", is_person=True, views=900_000, thumbnail="x", length=90_000)
    others = [cand(10 + i, f"Physicist {i}", is_person=True, views=500_000) for i in range(6)]
    top = people.top_people(words, [famous, *others, exact], embed=fake_embed)
    assert top[0]["title"] == "Albert Einstein" and len(top) == 5 and set(top[0]) == KEYS
    assert top[0]["url"] == "https://en.wikipedia.org/wiki/Albert_Einstein"
    assert [c["score"] for c in top] == sorted((c["score"] for c in top), reverse=True)

    obscure = cand(3, "Albert Einstein", is_person=True, views=50)  # rerank drops it as "obscure person"
    top = people.top_people(words, [famous, obscure], embed=fake_embed)
    assert [c["title"] for c in top] == ["Albert Einstein", "Stephen Hawking"]
    assert people.top_people(words, [], embed=fake_embed) == []


def claim(value, rank="normal", **quals):
    q = {p: [{"datavalue": {"value": {"time": t} if p.startswith("P5") else t}}] for p, t in quals.items()}
    return {"rank": rank, "mainsnak": {"datavalue": {"value": value}}, "qualifiers": q}


def test_parse_facts():
    labels = {"Q30": "United States", "Q39": "Switzerland", "Q183": "Germany", "Q145": "United Kingdom"}
    einstein = {
        "P21": [claim({"id": "Q6581097"})],
        "P27": [claim({"id": "Q183"}, P580="+1914", P582="+1933"), claim({"id": "Q39"}, P580="+1901"),
                claim({"id": "Q30"}, P580="+1940")],
        "P569": [claim({"time": "+1879-03-14T00:00:00Z"})], "P570": [claim({"time": "+1955-04-18T00:00:00Z"})],
    }
    assert people.parse_facts(einstein, labels.get) == {
        "gender": "male", "citizenship": "United States", "born": 1879, "died": 1955}
    caesar = {"P21": [claim({"id": "Q6581097"})], "P569": [claim({"time": "-0100-07-12T00:00:00Z"})],
              "P570": [claim({"time": "-0044-03-15T00:00:00Z"})]}
    assert people.parse_facts(caesar, labels.get) == {"gender": "male", "citizenship": None, "born": -100, "died": -44}
    pref = {"P21": [claim({"id": "Q6581072"})],
            "P27": [claim({"id": "Q30"}), claim({"id": "Q145"}, rank="preferred"), claim({"id": "Q39"}, "deprecated")]}
    assert people.parse_facts(pref, labels.get)["citizenship"] == "United Kingdom"
    assert people.parse_facts(pref, labels.get)["gender"] == "female"
    assert people.parse_facts({}, labels.get) == dict.fromkeys(("gender", "citizenship", "born", "died"))


def test_facts_without_wikidata():
    people._client = lambda: FakeClient({}, {})
    assert people.facts(42) == dict.fromkeys(("gender", "citizenship", "born", "died"))


ARTICLE = "\n".join([
    "Ada Lovelace was an English mathematician. " * 12,
    "Early life",
    "She was born in London. Her father was the poet Lord Byron. " * 8,
    "Education",
    "She studied mathematics with Mary Somerville and Augustus De Morgan at home. " * 8,
    "Analytical Engine",
    "She wrote the first algorithm intended for the Analytical Engine of Charles Babbage. " * 8,
    "Death",
    "She died of uterine cancer in 1852 at the age of 36. " * 9,
    "See also",
    "List of women in mathematics",
    "References",
    "Some citation text that must never be used. " * 20,
])


def test_passages():
    ps = people.passages(ARTICLE)
    assert ps[0].startswith("Ada Lovelace") and not any("citation" in p or "List of women" in p for p in ps)
    assert all(50 <= len(p.split()) <= 200 for p in ps), [len(p.split()) for p in ps]
    assert any(p.startswith("Education: She studied") for p in ps)


def test_chunks_keywords():
    assert people.rerank._model is None  # offline: keyword overlap path
    out = people.chunks("Where did you study mathematics?", ARTICLE, k=2)
    assert len(out) == 2 and out[0].startswith("Ada Lovelace") and "studied mathematics" in out[1]
    out = people.chunks("What caused your death?", ARTICLE, k=3)  # matches the "Death:" heading cue
    assert out[0].startswith("Ada Lovelace") and any("uterine cancer" in p for p in out)
    assert people.chunks("anything", "Short article. Only one passage.") == ["Short article. Only one passage."]


def online():
    import requests
    try:
        requests.head("https://en.wikipedia.org", timeout=3)
        return True
    except requests.RequestException:
        return False


class LinkClient:
    """The person's wikitext (prop=revisions) and one page per title (titles=)."""

    def __init__(self, wikitext, pages):
        self.wikitext, self.pages, self.titles = wikitext, pages, []

    def _get(self, params):
        if params.get("prop") == "revisions":
            return {"query": {"pages": [{"pageid": 1, "title": "Sukarno",
                                         "revisions": [{"slots": {"main": {"content": self.wikitext}}}]}]}}, "net"
        self.titles.append(params["titles"])
        return {"query": {"pages": [self.pages.get(params["titles"], {"title": params["titles"], "missing": True})]}}, "net"


def test_related_card():
    wikitext = ("Born in [[Surabaya]]. He [[Proclamation of Indonesian Independence|proclaimed Indonesian independence]] "
                "after the [[Surrender of Japan|Japanese surrender]] and the [[Japan]] years. [[File:Sukarno.jpg|thumb]] "
                "[[Sukarno]] [[1945]] studied [[civil engineering]] in [[Bandung (disambiguation)|Bandung]] "
                "and fought for [[independence]] with [[Mohammad Hatta#Early life|Hatta]].")
    pages = {t: {"title": t, "description": t + " desc", "thumbnail": {"source": "http://img"}} for t in
             ("Surabaya", "Proclamation of Indonesian Independence", "Surrender of Japan", "Japan", "Civil engineering",
              "Mohammad Hatta")}
    pages["Bandung (disambiguation)"] = {"title": "Bandung (disambiguation)", "pageprops": {"disambiguation": ""}}
    people._client = lambda: LinkClient(wikitext, pages)
    links = people.links(1)
    assert links["proclaimed indonesian independence"] == links["proclamation of indonesian independence"]
    assert "sukarno" not in links and "1945" not in links and not any("file" in k for k in links)
    assert links["hatta"] == "Mohammad Hatta"  # the #section is dropped
    title = lambda text: (people.related(1, text) or {}).get("title")
    assert title("I proclaimed Indonesian independence in Jakarta.") == "Proclamation of Indonesian Independence"
    assert title("I was born in Surabaya and studied civil engineering.") == "Surabaya"  # first mention wins
    assert title("After the Japanese surrender, we moved fast.") == "Surrender of Japan"  # longer phrase at one spot
    assert title("Independence was everything; independence for all.") is None  # common word, not a name
    assert title("Japan was hard. My friend Hatta helped.") == "Mohammad Hatta"  # one word at sentence start: skipped
    assert title("I lived in Bandung.") is None  # disambiguation page, nothing else mentioned
    card = people.related(1, "Born in Surabaya.")
    assert card == {"title": "Surabaya", "description": "Surabaya desc", "extract": "", "thumbnail": "http://img",
                    "url": "https://en.wikipedia.org/wiki/Surabaya"}
    print("ok test_related_card")


def test_network():
    import importlib
    importlib.reload(people)  # drop the fake client
    people.rerank.load_model()
    people.find_people(["warm", "up"])  # TLS handshake out of the timings
    for words, want in [(["albert", "einstein"], "Albert Einstein"), (["football", "portugal"], "Cristiano Ronaldo"),
                        (["julius", "caesar"], "Julius Caesar")]:
        t = time.perf_counter()
        top = people.top_people(words, people.find_people(words))
        ms = (time.perf_counter() - t) * 1000
        print(f"  {' '.join(words)}: {ms:.0f}ms {[c['title'] for c in top]}")
        assert top[0]["title"] == want and set(top[0]) == KEYS, top
    einstein = 736
    f = people.facts(einstein)
    assert f == {"gender": "male", "citizenship": "United States", "born": 1879, "died": 1955}, f
    text = people.article_text(einstein)
    assert len(text.split()) > 5000 and text.startswith("Albert Einstein")
    t = time.perf_counter()
    out = people.chunks("did you play music?", text)
    print(f"  chunks (cold, embeds {len(people.passages(text))} passages): {(time.perf_counter() - t) * 1000:.0f}ms")
    assert len(out) == 4 and out[0].startswith("Albert Einstein") and any("violin" in p for p in out), out


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    real_client = people._client
    test_find_people()
    test_name_match()
    test_top_people()
    test_parse_facts()
    test_facts_without_wikidata()
    test_passages()
    test_chunks_keywords()
    test_related_card()
    people._client = real_client
    print("offline ok")
    if online():
        test_network()
        print("network ok")
    else:
        print("network tests skipped (Wikipedia unreachable)")
