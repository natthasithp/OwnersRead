"""A document -> the parts that are read one by one. No model here: the same text always gives the same parts."""
from __future__ import annotations

import re

SIZE = 6500                  # characters of one part: the writer and the checker see the same whole part
BEFORE = 2500                # characters of the part before, as context


def split(text: str, size: int = SIZE) -> list:
    """Cuts at empty lines, then at line ends, then hard. Nothing is dropped except white space at the cuts."""
    t = (text or "").strip()
    if len(t) <= size:
        return [t] if t else []
    out, cur = [], ""
    for block in re.split(r"(\n\s*\n)", t):
        if len(block) > size and len(cur) < 200:                 # a heading stays with its text
            block, cur = cur + block, ""
        while len(block) > size:
            cut = block.rfind("\n", 0, size)
            cut = cut if cut > size // 2 else size
            if cur:
                out.append(cur)
                cur = ""
            out.append(block[:cut])
            block = block[cut:]
        if len(cur) + len(block) > size:
            out.append(cur)
            cur = block
        else:
            cur += block
    if cur:
        out.append(cur)
    out = [x.strip() for x in out if x.strip()]
    for i in range(len(out) - 1):                                # a heading left at the end of a part goes with its text into the next one
        body, _nl, last = out[i].rpartition("\n")
        last = last.strip()
        heading = last.startswith("#") or (2 < len(last) <= 80 and "|" not in last and not re.search(r"[.,;:!?)\d]$", last)
                                           and re.match(r"[A-Z\u0e00-\u0e7f]", last))
        if body and heading and len(last) + 1 + len(out[i + 1]) <= size and not out[i + 1][:1].islower():
            out[i], out[i + 1] = body.rstrip(), last + "\n" + out[i + 1]
    return out


def split_chapters(chapters: list, size: int = SIZE) -> list:
    """The parts of a book that brings its own chapters: a part never spans two of them."""
    out: list = []
    for title, body in chapters:
        out += split(body if body.lstrip().startswith("#") or not title else "## %s\n\n%s" % (title, body), size)
    return out


def before(parts: list, i: int) -> str:
    """The end of the part before part i (1 = the first). A part is written and checked alone, and "the hens" may be named one part earlier.
    When the cut fell inside a table, its first row (the names of the columns) comes along."""
    if i < 2 or i > len(parts):
        return ""
    prev = parts[i - 2]
    tail = prev[-BEFORE:]
    m = re.search(r"[.!?]\s+|\n", tail) if len(prev) > BEFORE else None
    tail = (tail[m.end():] if m and m.end() < len(tail) // 2 else tail).strip()
    if parts[i - 1].lstrip().startswith("|"):
        head = ""
        for ln in reversed(prev.rstrip().splitlines()):
            if ln.count("|") < 2:
                break
            head = ln.strip()
        if head and head not in tail:
            tail = head + "\n" + tail
    return tail


CITE = re.compile(r"(?i)\bdoi\b|\bet al\b|google scholar|\[pubmed\]|\[crossref\]|https?://|\b(?:19|20)\d\d[a-z]?\s*[;:).,]"
                  r"|\bvol\.|\bpp?\.\s*\d|\bpatent\b|\b(?:19|20)\d\d [A-Z][a-z]{2,8} \d")
# the start of one entry: "12." "[12]" "E2." · "Surname AB" · "Surname et al. (2015)." · an APA line "... (2019)." "... (n.d.)."
_ENTRY = re.compile(r"(?:[-*•]\s*)?(?:[\[(]?[A-Z]?\d{1,3}[\]).]|[A-ZÀ-Ž][\w’'-]+,?\s+[A-ZÀ-Ž]{1,3}\b"
                    r"|[^.]{2,60}?(?:et al\.\s*)?\((?:19|20)\d\d[a-z]?\)\.|.{2,250}?\((?:(?:19|20)\d\d[^)]{0,20}|n\.d\.)\)\.\s)")
# what a journal prints under its references: licence, addresses, ids, reviewers
_SMALL_PRINT = re.compile(r"(?i)©|open.access article|creative commons|\*?correspondence:|\borcid\b|claims expressed in this article"
                          r"|^[^.;:]{5,120}\b(?:university|institute|hospital|college)\b[^.;:]{0,90}$|^[-*•]?\s*(?:keywords?|citation|received|accepted)\b")


def is_reference_list(part: str) -> bool:
    """True: the part is a bibliography and holds no text of the document. Such a part becomes no note."""
    lines = [x.strip() for x in (part or "").splitlines() if len(x.strip()) > 25]
    entry = total = n = 0
    inside = False                                               # the line before belongs to an entry: a broken entry goes on
    for x in lines:
        if _SMALL_PRINT.search(x) and not re.match(r"(?:[-*•]\s*)?[\[(]?\d{1,3}[\]).]", x):
            continue
        n += 1
        total += len(x)
        starts = bool(_ENTRY.match(x)) and len(x) < 700
        if starts and (CITE.search(x) or len(x) < 200 and x.startswith("[")) or \
                inside and len(x) < 200 and (x[0].islower() or re.search(r"\bvol\.|\bpp?\.\s*\d", x)):
            entry += len(x)
            inside = True
        elif len(x) >= 300 and not CITE.search(x):
            return False                                         # a paragraph of its own: text to read
        else:
            inside = False
    return n >= 3 and entry >= 0.8 * total
