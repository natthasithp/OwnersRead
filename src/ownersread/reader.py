"""The run: fetch, cut into parts, write, check with the second model, save, index."""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor

from . import model, note, orders, source, split
from .library import Library
from .search import Index, open_note
from .settings import Settings, load

LOG = logging.getLogger("ownersread")
SILENT_STOP = 3              # calls in a row without an answer: the model is down or its day is used up
MIN_BODY = 120


class OwnersRead:
    """clean(text) -> text runs over every document before it is cut and takes out orders to an AI: the built-in short list, or your own filter."""

    def __init__(self, settings, clean=orders.take_out):
        self.s: Settings = settings if isinstance(settings, Settings) else load(settings)
        self.library = Library(self.s.library)
        self.index = Index(self.s)
        self.clean = clean

    # -- for your agent
    def add(self, where: str, topic: str = "general", title: str = "", again: bool = False) -> bool:
        return self.library.add(where, topic, title, again)

    def search(self, question: str, k: int = 5, topic: str = "") -> dict:
        return self.index.search(question, k, topic)

    def open(self, rel: str, offset: int = 0) -> dict:
        return open_note(self.library, rel, offset)

    def status(self) -> dict:
        return self.library.status()

    def sync(self, force: bool = False) -> dict:
        return self.index.sync(self.library.notes(), force)

    # -- the run
    def run(self, minutes: float = 0) -> dict:
        """One run over the queue. minutes = no new part is started after that (0 = until all is done or a model stops answering).
        What is left waits for the next run. Raises Busy when another run is going."""
        with self.library.lock():
            end = time.monotonic() + 60 * minutes if minutes else float("inf")
            self.out = {"fetched": 0, "failed": 0, "written": 0, "saved": 0, "refused": 0, "references": 0}
            self._check(end)                                     # drafts an earlier run left
            seen: set = set()
            while time.monotonic() < end and not self.out.get("writer_down"):
                src = next((s for s in self.library.sources() if s["where"] not in seen), None)      # a book's pages join while the run goes on
                if src is None:
                    break
                seen.add(src["where"])
                if src["state"] == "waiting":
                    self._fetch(src)
                if src["state"] == "reading":
                    self._write(src, end)
                    self._check(end, src["where"])
            try:
                self.out["index"] = self.sync()
            except Exception as e:  # noqa: BLE001 - the notes are safe on disk; the next run or `index` brings them in
                LOG.error("not indexed: %s", e)
                self.out["index_error"] = str(e)
            return self.out

    def _fetch(self, src: dict) -> None:
        lib = self.library
        try:
            doc = source.read(src["where"], self.s.pdf_command, self.s.fallback_reader)
            doc.text, doc.chapters = self.clean(doc.text), [(t, self.clean(b)) for t, b in doc.chapters]
            if not doc.text.strip():
                raise source.SourceError("nothing left after the filter against orders to an AI", final=True)
            parts = [p for p in (split.split_chapters(doc.chapters) if doc.chapters else split.split(doc.text)) if not split.is_reference_list(p)]
            if not parts:
                raise source.SourceError("only a reference list", final=True)
        except source.SourceError as e:
            src["tries"] += 1
            src.update(why=str(e), state="failed" if e.final or src["tries"] >= 3 else "waiting")
            lib.save(src)
            self.out["failed"] += 1
            LOG.warning("%s: %s", src["where"], e)
            return
        most = self.s.max_parts
        cut = "longer than %d parts, the end is not read" % most if len(parts) > most else ""
        title = src["title"] or self._title(doc)
        if not src["title"]:                                     # one chapter page: the book's other pages join the queue
            book = source.whole_book(src["where"]) if src["where"].startswith("http") else {}
            for n, (url, label) in enumerate(book.get("pages", []), 1):
                name = "%s: %s" % (book["title"] or title, label)
                if url.lower() == src["where"].lower():
                    title = name
                else:
                    lib.add(url, src["topic"], name, n=n)
        lib.cut(src, title, parts[:most], cut)
        self.out["fetched"] += 1

    def _title(self, doc) -> str:
        """When neither the document nor its page names it well, the writer copies the title out of the first page. Kept only if it stands there."""
        if not source.junk_title(doc.title) and len(doc.title.split()) > 1:
            return doc.title
        top = doc.text[:3500]
        got = model.first(self.s.models["writer"], "Copy the title of this document exactly as it is written in the text, in its own language, on one line, "
                          "at most 110 characters. No quotes, no explanation. Answer NONE if the text shows no title.\n\n" + top, max_tokens=120) or ""
        got = " ".join(got.strip().strip('"«»*# ').split())[:120]
        return got if got and got != "NONE" and not source.junk_title(got) and source.title_stands_in(got, top) else doc.title

    def _draft(self, src: dict, i: int, fix: str) -> str:
        """The body of part i as the writer gives it and code puts it right, note.REF_ONLY, or "" = no usable answer."""
        texts = [p["text"] for p in src["parts"]]
        part, ctx = texts[i], split.before(texts, i + 1)
        title = src["title"] + (" (part %d of %d)" % (i + 1, len(texts)) if len(texts) > 1 else "")
        ask = note.write_prompt(self.s.name, self.s.about, src["topic"], title, src["where"], part, ctx, self.s.thai, fix)

        def usable(answer):
            if note.references_only(answer, part):
                return note.REF_ONLY
            return "" if len(answer.strip()) < MIN_BODY or note.stray_letters(answer, part) else answer.strip()
        body = model.first([s for s in self.s.models["writer"] for _ in range(2 if self.s.thai else 1)], ask, usable, system=note.WRITER,
                           max_tokens=note.WRITE_TOKENS, temperature=0.3) or ""
        if not body or body == note.REF_ONLY:
            return body
        return note.add_missing_figures(note.true_quotes(body, ctx + "\n" + part), part)

    def _write(self, src: dict, end: float) -> None:
        todo = [i for i, p in enumerate(src["parts"]) if p["state"] == "todo"][:self.s.parts_per_visit]
        silent = 0

        def one(i):
            return i, "" if time.monotonic() >= end or silent >= SILENT_STOP else self._draft(src, i, src["parts"][i]["why"])
        with ThreadPoolExecutor(max(1, self.s.workers)) as pool:
            for i, body in pool.map(one, todo):
                p = src["parts"][i]
                if not body:
                    silent += time.monotonic() < end
                    continue
                silent = 0
                if body == note.REF_ONLY:
                    p["state"] = "skipped"
                    p["why"] = "only a reference list"
                    self.out["references"] += 1
                else:
                    p.update(state="draft", draft=body, attempt=1)
                    self.out["written"] += 1
                self.library.finish(src)
        if silent >= SILENT_STOP:
            self.out["writer_down"] = True

    def judge(self, src: dict, i: int, body: str):
        """(ok, reason) of the second model, None = no verdict: then the draft waits, it never passes."""
        texts = [p["text"] for p in src["parts"]]
        title = src["title"] + (" (part %d of %d)" % (i + 1, len(texts)) if len(texts) > 1 else "")
        return model.first(self.s.models["checker"], note.check_prompt(title, src["where"], texts[i], body, split.before(texts, i + 1)), note.verdict,
                           system=note.CHECKER, max_tokens=note.CHECK_TOKENS, timeout=90)

    def _check(self, end: float, where: str = "") -> None:
        silent = 0
        for src in [self.library.get(where)] if where else self.library.sources():
            for i, p in enumerate(src["parts"]):
                while p["state"] == "draft" and silent < SILENT_STOP and time.monotonic() < end:
                    got = self.judge(src, i, p["draft"])
                    if got is None:
                        silent += 1
                        break
                    silent, (ok, why) = 0, got
                    if ok:
                        self.library.save_note(src, i, p["draft"])
                        self.out["saved"] += 1
                    elif p.get("attempt", 1) > 1:
                        self.library.refuse(src, p, why)
                        self.out["refused"] += 1
                    else:                                        # refused once: written again with the reason, and judged again
                        body = self._draft(src, i, why)
                        if not body or body == note.REF_ONLY:
                            self.library.refuse(src, p, why)
                            self.out["refused"] += 1
                        else:
                            p.update(draft=body, attempt=2)
                            self.library.save(src)
        if silent >= SILENT_STOP:
            self.out["checker_down"] = True
