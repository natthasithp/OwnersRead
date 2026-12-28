"""The notes in Meilisearch: words and meaning in one search, the question in both languages, the best notes put first by a model.

Nothing here is needed for an answer except Meilisearch and the embedder: a translator or reranker that is busy or gone leaves the plain order,
with a line in the log.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request

from . import model, note
from .settings import Settings

LOG = logging.getLogger("ownersread.search")
CHUNK, OVERLAP, EXCERPT, PAGE = 1100, 80, 300, 12000
POOL = 12                                            # different notes the reranker sees
TRANSLATE_S, SECOND_S = 6, 12                        # seconds for the translation, and to wait for the second language after the first
_THAI = re.compile("[\u0e00-\u0e7f]")
_PART = re.compile(r"-p\d{2,3}(?=\.md$)")


class SearchError(RuntimeError):
    """Meilisearch or the embedder does not answer. A search that fails raises; it never looks like "nothing found"."""


# ---- a note -> pieces -----------------------------------------------------------------------------------------------------------------
def _pieces(text: str, size: int) -> list:
    """A long line cut at spaces (Thai: between phrases), each piece beginning with the end of the one before."""
    out = []
    while len(text) > size:
        cut = max(text.rfind("\n", size // 2, size), text.rfind(" ", size // 2, size))
        cut = cut if cut > 0 else size
        out.append(text[:cut].strip())
        back = text.find(" ", cut - OVERLAP, cut)
        text = text[back if back > 0 else cut:].strip()
    return [x for x in (*out, text) if x]


def chunks(body: str, size: int = CHUNK) -> list:
    """[(heading, text)] cut at the headings, then at line ends."""
    out, head, cur, n = [], "", [], 0

    def flush():
        nonlocal cur, n
        t = "\n".join(cur).strip()
        out.extend((head, p) for p in _pieces(t, size))
        cur, n = [], 0
    for ln in (body or "").splitlines():
        s = ln.strip()
        if s.startswith(("## ", "### ")):
            flush()
            head = s.lstrip("# ")
            continue
        if n + len(ln) > size and cur:
            flush()
        cur.append(ln)
        n += len(ln) + 1
    flush()
    return out


def documents(rel: str, head: dict, body: str) -> list:
    title = re.sub(r"\s*\(part \d+ of \d+\)$", "", head.get("title") or rel)       # the part number would stand in front of every piece
    out = []
    for i, (section, text) in enumerate(chunks(body)):
        text = re.sub(r"[ \t]*\(part \d+ of \d+\)", "", text)
        content = "[%s · %s%s]\n%s" % (head.get("topic", ""), title, " · " + section if section else "", text)
        out.append({"id": hashlib.sha1(("%s#%d" % (rel, i)).encode("utf-8")).hexdigest(), "note": rel, "topic": head.get("topic", ""), "title": title,
                    "source": head.get("source", ""), "content": content, "hash": hashlib.sha1(content.encode("utf-8")).hexdigest()})
    return out


def _for_vector(content: str) -> str:
    """Long addresses mean nothing to a vector and fill the space: only the site's name stays. The stored text keeps them."""
    return re.sub(r"https?://[^\s)<>\]]{60,}", lambda m: m.group(0).split("/")[2], content)


# ---- Meilisearch ----------------------------------------------------------------------------------------------------------------------
class Index:
    def __init__(self, settings: Settings):
        self.s = settings
        self.url, self.name = settings.search["url"].rstrip("/"), settings.search["index"]
        self.embedder = settings.models["embedder"][0]

    def _call(self, method: str, path: str, body=None, timeout: float = 30):
        headers = {"Content-Type": "application/json", "User-Agent": model.AGENT}
        key = os.environ.get(self.s.search.get("key_env") or "", "")
        if key:
            headers["Authorization"] = "Bearer " + key
        rq = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode("utf-8"), method=method, headers=headers)
        try:
            with urllib.request.urlopen(rq, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise SearchError("Meilisearch: HTTP %d on %s" % (e.code, path)) from None
        except OSError as e:
            raise SearchError("Meilisearch does not answer (%s)" % type(e).__name__) from None
        return json.loads(raw) if raw else {}

    def _done(self, task, timeout: float = 900) -> None:
        end = time.monotonic() + timeout
        uid = (task or {}).get("taskUid")
        if uid is None:
            raise SearchError("Meilisearch gave no task number")
        while time.monotonic() < end:
            t = self._call("GET", "/tasks/%d" % uid) or {}
            if t.get("status") == "succeeded":
                return
            if t.get("status") in ("failed", "canceled"):
                raise SearchError("Meilisearch: %s" % ((t.get("error") or {}).get("message") or t["status"]))
            time.sleep(0.2)
        raise SearchError("Meilisearch did not finish in %d s" % timeout)

    def _have(self) -> dict:
        """{id: hash} of what the index holds, {} when there is none yet (it is made then)."""
        base = "/indexes/%s" % self.name
        if self._call("GET", base) is None:
            self._done(self._call("POST", "/indexes", {"uid": self.name, "primaryKey": "id"}))
        want = {"searchableAttributes": ["title", "content"], "filterableAttributes": ["topic", "note"],
                "localizedAttributes": [{"attributePatterns": ["*"], "locales": ["tha", "eng"] if self.s.thai else ["eng"]}],
                "embedders": {"default": {"source": "userProvided", "dimensions": int(self.embedder["dimensions"])}}}
        now = self._call("GET", base + "/settings") or {}
        if any(now.get(k) != v for k, v in want.items() if k != "embedders") or \
                ((now.get("embedders") or {}).get("default") or {}).get("dimensions") != int(self.embedder["dimensions"]):
            self._done(self._call("PATCH", base + "/settings", want))
        out: dict = {}
        while True:
            got = self._call("POST", base + "/documents/fetch", {"fields": ["id", "hash"], "limit": 1000, "offset": len(out)}) or {}
            rows = got.get("results") or []
            out.update((r["id"], r["hash"]) for r in rows)
            if len(rows) < 1000:
                return out

    def sync(self, notes: list, force: bool = False) -> dict:
        """Brings the index to what the note files hold: new and changed pieces are embedded, the pieces of notes that went are dropped.
        It refuses to drop more than half of a big index (a folder that is not mounted looks empty); force=True drops."""
        docs = {d["id"]: d for n in notes for d in documents(*n)}
        have = self._have()
        gone = [i for i in have if i not in docs]
        if len(gone) > 200 and len(gone) * 2 > len(have) and not force:
            raise SearchError("%d of %d pieces would be dropped: is the notes folder there? (index --force drops them)" % (len(gone), len(have)))
        todo = [d for i, d in docs.items() if have.get(i) != d["hash"]]
        base, size = "/indexes/%s/documents" % self.name, int(self.embedder.get("batch") or 32)
        for i in range(0, len(todo), size):
            part = todo[i:i + size]
            vectors = model.embed(self.embedder, [_for_vector(d["content"]) for d in part])
            self._done(self._call("POST", base, [dict(d, _vectors={"default": v}) for d, v in zip(part, vectors)], timeout=120))
        for i in range(0, len(gone), 1000):
            self._done(self._call("POST", base + "/delete-batch", gone[i:i + 1000]))
        return {"notes": len(notes), "pieces": len(docs), "new": len(todo), "dropped": len(gone)}

    # -- searching
    def _raw(self, q: str, limit: int, topic: str) -> list:
        try:
            vector = model.embed(self.embedder, [q], timeout=25)[0]
        except model.ModelError as e:
            raise SearchError("the question got no vector: %s" % e) from None
        body = {"q": q, "limit": limit, "vector": vector, "hybrid": {"embedder": "default", "semanticRatio": 0.5}, "showRankingScore": True}
        if topic:
            body["filter"] = 'topic = "%s"' % topic.replace("\\", "").replace('"', "")
        got = self._call("POST", "/indexes/%s/search" % self.name, body)
        if got is None:
            raise SearchError("there is no index yet: run `ownersread index`")
        return got["hits"]

    def one(self, q: str, k: int, topic: str, steps: list) -> list:
        """One language: the pool, one hit for each document, a piece that holds the whole question word for word first, the rest by the reranker."""
        hits = by_document(self._raw(q, min(3 * k, 50), topic))
        want = "".join(q.lower().split())
        exact = next((h for h in hits if want in "".join(h["content"].lower().split())), None)
        rest = [h for h in hits if h is not exact]
        return (([exact] if exact else []) + rerank(q, rest, steps))[:k]

    def search(self, q: str, k: int = 5, topic: str = "") -> dict:
        """{"hits": [{"note", "title", "source", "excerpt", "more_parts"?}], "also_searched"?}. Raises SearchError."""
        q, k = q.strip(), max(1, min(int(k), 20))
        if not q:
            raise SearchError("an empty question")
        to = other_language(q) if self.s.thai and self.s.models.get("translator") else ""
        box: dict = {}

        def second():
            try:
                box["q"] = translate(self.s.models["translator"], q, to)
                if box["q"]:                                     # its order: the first reranker only, the question must not wait for it
                    box["hits"] = self.one(box["q"], k, topic, (self.s.models.get("reranker") or [])[:1])
            except Exception as e:  # noqa: BLE001 - the second language can only add
                LOG.warning("second language left out: %s", e if isinstance(e, SearchError) else type(e).__name__)
        t = threading.Thread(target=contextvars.copy_context().run, args=(second,), daemon=True) if to else None
        if t:
            t.start()
        hits = self.one(q, k, topic, self.s.models.get("reranker") or [])
        if t:
            t.join(SECOND_S)
            if t.is_alive():
                LOG.warning("second language not ready in %d s, left out", SECOND_S)
                box = {}
        both = bool(box.get("hits"))
        hits = merge(hits, box["hits"], k) if both else hits
        out = {"question": q, "hits": [{"note": h["note"], "title": h["title"], "source": h["source"], "excerpt": h["content"][:EXCERPT],
                                        **({"more_parts": h["more_parts"]} if h.get("more_parts") else {})} for h in hits]}
        return dict(out, also_searched=box["q"]) if both else out


def by_document(hits: list) -> list:
    """The best piece of each document; the other parts of it that matched are named in `more_parts` (at most 5)."""
    out, seen = [], {}
    for h in hits:
        k = _PART.sub("", h["note"])
        if k not in seen:
            seen[k] = h = dict(h, more_parts=[])
            out.append(h)
        elif h["note"] != seen[k]["note"] and h["note"] not in seen[k]["more_parts"] and len(seen[k]["more_parts"]) < 5:
            seen[k]["more_parts"].append(h["note"])
    return out


def merge(first: list, second: list, k: int) -> list:
    """Rank by rank, the asked language first, each note once."""
    out, seen = [], set()
    for i in range(max(len(first), len(second))):
        for hits in (first, second):
            if i < len(hits) and hits[i]["note"] not in seen:
                seen.add(hits[i]["note"])
                out.append(hits[i])
    return out[:k]


# ---- the two languages ----------------------------------------------------------------------------------------------------------------
def other_language(q: str) -> str:
    """The language to search as well: "English", "Thai", or "" when there is nothing to translate (a code, a number, one word)."""
    if len(q) > 1000:
        return ""
    if _THAI.search(q):
        return "English"
    return "Thai" if len(re.findall(r"[A-Za-z]{2,}", re.sub(r"\S*\d\S*", " ", q))) >= 2 else ""


def clean_translation(answer: str, to: str, q: str) -> str:
    """The translation as a search text, "" when it is none: the wrong language, an essay, the question itself."""
    t = " ".join((answer or "").split()).strip(" \"'“”`")
    if not t or t == q or len(t) > 4 * len(q) + 200:
        return ""
    return t if bool(_THAI.search(t)) == (to == "Thai") else ""


def translate(steps: list, q: str, to: str) -> str:
    return model.first(steps, "Translate this question into %s. Return the translation only.\n\n%s" % (to, q),
                       usable=lambda a: clean_translation(a, to, q), max_tokens=800, timeout=TRANSLATE_S) or ""


def order_of(answer: str) -> list:
    """The order in a reranker's answer: [2,0,1], inside a fence or an object, or bare."""
    m = re.search(r"\[[\d,\s]+\]", answer or "") or re.fullmatch(r"\s*\d+(?:\s*,\s*\d+)+\s*", answer or "")
    return [int(x) for x in re.findall(r"\d+", m.group(0))] if m else []


def rerank(q: str, hits: list, steps: list) -> list:
    """The hits by how well they fit the question; without an answer from a model, the order they came in."""
    pool = hits[:POOL]
    if len(pool) < 2 or not steps:
        return hits
    prompt = ("Question: %s\n\nPassages:\n%s\n\nPut the passage numbers in order from the one that fits the question best to the one that fits least. "
              "Answer with a JSON array of numbers only, such as [3,0,1]" % (q, "\n".join("[%d] %s" % (i, h["content"][:200]) for i, h in enumerate(pool))))
    order = model.first(steps, prompt, usable=lambda a: [i for i in dict.fromkeys(order_of(a)) if i < len(pool)], max_tokens=512, timeout=15)
    if not order:
        LOG.warning("no reranker answered: the search engine's own order")
        return hits
    return [pool[i] for i in order] + [h for i, h in enumerate(pool) if i not in order] + hits[POOL:]


def page(text: str, offset: int = 0, limit: int = PAGE) -> dict:
    """A long note in pages, so it does not fill an agent's window at once."""
    end = max(0, offset) + limit
    return {"text": text[max(0, offset):end], "next_offset": end if end < len(text) else None}


def open_note(library, rel: str, offset: int = 0) -> dict:
    head, body = note.parse(library.read(rel))
    return {"note": rel, "title": head.get("title", rel), "source": head.get("source", ""), **page(body, offset)}
