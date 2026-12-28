"""The library on disk: notes/ (Markdown files), sources/ (the queue: one JSON file for each document), replaced/ (what a new reading took over).

A document stays in the queue until every part is a note, is only a reference list, or was refused in MAX_ROUNDS runs. Nothing is lost silently:
status() names what is missing and why.
"""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
from contextlib import contextmanager

from . import note

LOG = logging.getLogger("ownersread.library")
MAX_ROUNDS = 3


class Busy(RuntimeError):
    """Another run holds the library."""


def today() -> str:
    return dt.date.today().isoformat()


def slug(s: str) -> str:
    s = re.sub(r"[^\w\s\u0e00-\u0e7f-]", "", (s or "").lower())
    return re.sub(r"[\s_-]+", "-", s)[:40].strip("-") or "note"


class Library:
    def __init__(self, root: str):
        self.root = root
        for d in ("notes", "sources"):
            os.makedirs(os.path.join(root, d), exist_ok=True)

    def path(self, *more) -> str:
        return os.path.join(self.root, *more)

    @contextmanager
    def lock(self):
        """One run at a time. The queue may be added to while a run goes on: every document has its own file."""
        with open(self.path(".lock"), "w") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Busy("another run is using %s" % self.root) from None
            yield

    # -- the queue
    def _file(self, where: str) -> str:
        return self.path("sources", hashlib.sha1(where.encode("utf-8")).hexdigest()[:16] + ".json")

    def get(self, where: str) -> dict:
        try:
            with open(self._file(where), encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return {}

    def save(self, src: dict) -> None:
        self._write(self._file(src["where"]), json.dumps(src, ensure_ascii=False, indent=1))

    @staticmethod
    def _write(path: str, text: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(path + ".tmp", path)

    def sources(self) -> list:
        """Every document, the oldest order first. A file that cannot be read stops the run: going on would forget what is missing."""
        out = []
        for f in os.listdir(self.path("sources")):
            if f.endswith(".json"):
                with open(self.path("sources", f), encoding="utf-8") as fh:
                    out.append(json.load(fh))
        return sorted(out, key=lambda s: (s["added"], s.get("n", 0), s["where"]))

    def add(self, where: str, topic: str = "general", title: str = "", again: bool = False, n: int = 0) -> bool:
        """Puts a document in the queue. False: it is there already. again=True reads it once more; its notes stay in the search until the first
        new one passes, then they go to replaced/."""
        if not re.match(r"(?i)https?://", where):
            where = os.path.abspath(os.path.expanduser(where))
        old = self.get(where)
        if old and not again:
            return False
        topic = slug(topic)
        self.save({"where": where, "topic": topic, "title": title, "added": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "n": n,
                   "state": "waiting", "tries": 0, "why": "", "parts": [],
                   "old": [p["note"] for p in old.get("parts", []) if p["state"] == "saved"] or old.get("old", [])})
        return True

    def cut(self, src: dict, title: str, parts: list, cut: str = "") -> None:
        """The parts are on the list before the first one is written, so a stop at any moment loses nothing."""
        src["title"] = title
        taken = {p["note"] for s in self.sources() if s["where"] != src["where"] for p in s["parts"]}
        base = "%s/%s" % (src["topic"], slug(title))

        def names(b):
            return [b + ".md"] if len(parts) == 1 else ["%s-p%02d.md" % (b, i) for i in range(1, len(parts) + 1)]
        rels = names(base)
        if any(r in taken or r not in src["old"] and os.path.exists(self.path("notes", r)) for r in rels):       # another document of this title
            rels = names(base + "-" + hashlib.sha1(src["where"].encode("utf-8")).hexdigest()[:5])
        src["parts"] = [{"note": r, "text": t, "state": "todo", "rounds": 0, "why": "", "draft": ""} for r, t in zip(rels, parts)]
        src.update(state="reading", why="", cut=cut)
        self.save(src)

    def refuse(self, src: dict, part: dict, why: str) -> None:
        part["rounds"] += 1
        part.update(draft="", why=why or "no reason given", state="missing" if part["rounds"] >= MAX_ROUNDS else "todo")
        LOG.warning("%s: refused %d of %d times: %s", part["note"], part["rounds"], MAX_ROUNDS, part["why"])
        self.finish(src)

    def finish(self, src: dict) -> None:
        if src["parts"] and all(p["state"] in ("saved", "skipped", "missing") for p in src["parts"]):
            src["state"] = "done"
        self.save(src)

    # -- the notes
    def keep(self, rel: str) -> None:
        """Moves a note that a new reading takes over to replaced/<day>/. Never deleted."""
        src = self.path("notes", rel)
        if not os.path.exists(src):
            return
        dst = self.path("replaced", today(), rel)
        n = 1
        while os.path.exists(dst):
            n += 1
            dst = self.path("replaced", today(), "%s.%d" % (rel, n))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)

    def save_note(self, src: dict, i: int, body: str) -> str:
        """Part i (0 = first) becomes a file. The first part of a new reading that passes retires the whole earlier one."""
        p = src["parts"][i]
        for rel in src["old"]:
            self.keep(rel)
        src["old"] = []
        self.keep(p["note"])
        self._write(self.path("notes", p["note"]), note.render(src["title"], src["topic"], src["where"], body, p["text"], i + 1, len(src["parts"]), today()))
        p.update(state="saved", draft="", why="", at=today())
        self.finish(src)
        return p["note"]

    def notes(self) -> list:
        """The notes that are in the search: every .md file without `search: off` in its head."""
        out = []
        for folder, dirs, files in os.walk(self.path("notes")):
            dirs.sort()
            for f in sorted(files):
                if f.endswith(".md"):
                    rel = os.path.relpath(os.path.join(folder, f), self.path("notes")).replace(os.sep, "/")
                    head, body = note.parse(self.read(rel))
                    if head.get("search", "").lower() != "off":
                        out.append((rel, head, body))
        return out

    def read(self, rel: str) -> str:
        root = os.path.realpath(self.path("notes"))
        full = os.path.realpath(os.path.join(root, rel))
        if not full.startswith(root + os.sep):
            raise ValueError("outside the notes: %s" % rel)
        with open(full, encoding="utf-8", newline="") as fh:
            return fh.read()

    def search(self, rel: str, on: bool) -> None:
        """Takes a note out of the search (the file stays) or puts it back."""
        self._write(self.path("notes", rel), note.set_search(self.read(rel), on))

    def status(self) -> dict:
        out = {"documents": 0, "waiting": 0, "whole": 0, "parts": {}, "notes": len(self.notes()), "problems": []}
        for s in self.sources():
            out["documents"] += 1
            out["waiting"] += s["state"] == "waiting"
            gone = [i for i, p in enumerate(s["parts"], 1) if p["state"] == "missing"]
            for p in s["parts"]:
                out["parts"][p["state"]] = out["parts"].get(p["state"], 0) + 1
            out["whole"] += s["state"] == "done" and not gone and not s.get("cut")
            if gone or s["state"] == "failed" or s.get("cut"):
                out["problems"].append({"document": s["where"], "missing_parts": gone,
                                        "why": s["why"] or s.get("cut") or next(p["why"] for p in s["parts"] if p["state"] == "missing")})
        return out
