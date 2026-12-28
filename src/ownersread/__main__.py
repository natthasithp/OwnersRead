"""ownersread setup | add | run | status | search | open | index | hide | show"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys

from .library import Busy
from .reader import OwnersRead
from .search import SearchError
from .settings import EXAMPLE, SettingsError


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ownersread", description="Reads whole books and documents into checked notes, and finds the answers in them.")
    ap.add_argument("-s", "--settings", default=os.environ.get("OWNERSREAD_SETTINGS", "settings.json"))
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="write a first settings.json")
    p = sub.add_parser("add", help="put documents in the queue: addresses or files")
    p.add_argument("where", nargs="+")
    p.add_argument("--topic", default="general")
    p.add_argument("--title", default="")
    p.add_argument("--again", action="store_true", help="read it once more; the old notes are kept in replaced/")
    p = sub.add_parser("run", help="read what is in the queue")
    p.add_argument("--minutes", type=float, default=0, help="start no new part after this time")
    sub.add_parser("status", help="what is whole, what waits, what is missing and why")
    p = sub.add_parser("search", help="ask in English or Thai")
    p.add_argument("question")
    p.add_argument("-k", type=int, default=5)
    p.add_argument("--topic", default="")
    p = sub.add_parser("open", help="print a note")
    p.add_argument("note")
    p.add_argument("--offset", type=int, default=0)
    p = sub.add_parser("index", help="bring the search to what the note files hold")
    p.add_argument("--force", action="store_true")
    for name, text in (("hide", "take notes out of the search, the files stay"), ("show", "put them back")):
        sub.add_parser(name, help=text).add_argument("note", nargs="+")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    logging.getLogger("trafilatura").setLevel(logging.ERROR)
    try:
        if a.cmd == "setup":
            with open(a.settings, "x", encoding="utf-8") as fh:
                json.dump(EXAMPLE, fh, indent=2)
                fh.write("\n")
            print("wrote %s: put your models in, and your keys into the variables it names" % a.settings)
            return 0
        o = OwnersRead(a.settings)
        if a.cmd == "add":
            for w in a.where:
                print(("queued   " if o.add(w, a.topic, a.title, a.again) else "known    ") + w)
            return 0
        if a.cmd in ("hide", "show"):
            for n in a.note:
                o.library.search(n, a.cmd == "show")
            out = o.sync()
        else:
            out = {"run": lambda: o.run(a.minutes), "status": o.status, "search": lambda: o.search(a.question, a.k, a.topic),
                   "open": lambda: o.open(a.note, a.offset), "index": lambda: o.sync(a.force)}[a.cmd]()
        if a.cmd == "open":
            print(out["text"] + ("\n[more: --offset %d]" % out["next_offset"] if out["next_offset"] else ""))
        else:
            print(json.dumps(out, ensure_ascii=False, indent=1))
        return 1 if a.cmd == "run" and any(k in out for k in ("writer_down", "checker_down", "index_error")) else 0
    except (SettingsError, SearchError, Busy, OSError, ValueError, RuntimeError) as e:
        print("ownersread: %s" % (e if str(e) else type(e).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
