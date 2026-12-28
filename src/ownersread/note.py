"""One part -> one note: what the writer is asked, what code puts right afterwards, what the checker is asked, how its answer is read."""
from __future__ import annotations

import json
import re
import unicodedata

from .split import CITE

REF_ONLY = "REFERENCES ONLY"             # the writer's whole answer for a bibliography that split.is_reference_list did not see
WRITE_TOKENS, CHECK_TOKENS = 4000, 2000
WRITER = "You are an AI librarian who summarises knowledge accurately, never makes things up and always cites the source."
CHECKER = "You are a fair quality editor. You answer with JSON only."
FIGURES_HEAD, SOURCE_HEAD = "## Other figures in the source", "## Source text"
_ADDED = re.compile(r"(?m)^## (?:Other figures in the source|Source text)\s*$")


def write_prompt(name: str, about: str, topic: str, title: str, source: str, part: str, before: str = "", thai: bool = False, fix: str = "") -> str:
    who = "for %s, topic area %s.\n%s" % (name, topic, about + "\n" if about else "") if name else "on the topic area %s.\n" % topic
    return (
        "Write a 'knowledge summary' in English " + who + "Topic: «%s» (%s)\n" % (title, source)
        + ("End of the part before this one (context only, NOT text to summarise: use it to see whom, which kind, which place and which trial "
           "this part is about):\n" + before + "\n\n" if before else "")
        + "Full text of the page:\n" + part + "\n\n"
        + ("First line: 'Thai search words: ' and 5 to 12 Thai words or short phrases a Thai reader would type to find this text.\nThen write "
           if thai else "Write ")
        + "Markdown: ## Key ideas (3-8 bullets, every subject of the text), ## Figures, tables and studies "
        "(every number with its unit and condition · every table copied as a Markdown table with all its rows and cells · every named study or trial: "
        "who, which year, where, what result · nothing that Key ideas already says · none at all = leave this heading out), "
        + ("## Use for %s (2-3 concrete points), " % name if name else "") + "## Source (the address).\n"
        "Important rules: keep to the text above + only general knowledge of this topic that is commonly accepted. "
        "**Never make up numbers, statistics, names or specific facts that are not in the text**. If the text is too thin, write a broad "
        "'topic overview' and say clearly that it is an overview; do not write as if you summarised this page.\n"
        "Every number comes with its condition as in the source (breed or kind, system or method, place, year). "
        "NEVER give the number of one group as that of another group or as a general value. If the text does not say which kind or group it is, "
        "write 'this part of the source does not say'; do not guess.\n"
        "If the text above is only a list of cited works (a bibliography) with no text of the document itself, answer with these two words "
        "and nothing else: " + REF_ONLY + "\n"
        + ("If the source is in Thai, keep its key terms in Thai as written, in brackets.\n" if thai else "") +
        "Under every bullet of ## Key ideas add 1 more line starting with '  > ' and copy the source sentence that supports it word for word, "
        "in its own language, not translated, not shortened, at most 40 words (the system checks that it really stands in the text)."
        + ("\n\nThe version before this one was sent back because: " + fix[:300] + "\nWrite the whole text again, take out or correct the point "
           "that was criticised. Key ideas hold only what stands in the text above." if fix else ""))


def references_only(answer: str, part: str) -> bool:
    """The writer says "only a bibliography", and the part looks like one: 40% or more of it stands in lines that cite."""
    if not (answer or "").strip(" *`\"'.\n").upper().startswith(REF_ONLY) or len(answer.strip()) > 200:
        return False
    lines = [x.strip() for x in (part or "").splitlines() if len(x.strip()) > 25]
    return sum(len(x) for x in lines if CITE.search(x)) >= 0.4 * max(1, sum(map(len, lines)))


# ---- after the writer: code, no model -------------------------------------------------------------------------------------------------
_STRAY = "[\u0400-\u06ff\u0900-\u0dff\u0e80-\u0eff\u1000-\u109f\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]+"
_STRAY_RX = re.compile("(?<=[\u0e00-\u0e7f])%s|%s(?=[\u0e00-\u0e7f])" % (_STRAY, _STRAY))
_QUOTE = re.compile(r"^\s*(?:[-*]\s*)?>\s*(.+?)\s*$")
_FIGURE = re.compile(r"\d+(?:[.,]\d+)*")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z0-9(\"“\u0e00-\u0e7f])")
_THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")


def stray_letters(text: str, part: str = "") -> list:
    """Pieces of another script stuck to a Thai word that the source does not hold: a known fault of small models."""
    return [x for x in dict.fromkeys(_STRAY_RX.findall(text or "")) if x not in (part or "")][:5]


def _plain(s: str) -> str:
    """Letters and digits, small: a quote still matches after line breaks, hyphenation, ligatures and curly quotes."""
    return "".join(c for c in unicodedata.normalize("NFKC", s or "").lower() if c.isalnum() or "\u0e00" <= c <= "\u0e7f")


def true_quotes(body: str, source: str) -> str:
    """A source line under a claim stays only when it really stands in the source. The claim itself is for the checker."""
    hay, out = _plain(source), []
    for ln in (body or "").splitlines():
        m = _QUOTE.match(ln)
        if not m:
            out.append(ln)
            continue
        q = m.group(1).strip().strip('"“”«»\'').strip()
        parts = [x for x in (_plain(x) for x in re.split(r"\.\.\.|…", q)) if x]
        if parts and max(map(len, parts)) >= 12 and all(x in hay for x in parts):
            out.append("  > " + q[:400])
    return "\n".join(out).strip()


def figures(s: str) -> list:
    """The figures of a text as written, without thousands commas, Thai digits as 0-9."""
    return [re.sub(r",(?=\d{3}(?:\D|$))", "", x) for x in _FIGURE.findall((s or "").translate(_THAI_DIGITS))]


def missing_figures(body: str, part: str) -> list:
    have = set(figures(body))
    return [x for x in dict.fromkeys(figures(part)) if x not in have]


def add_missing_figures(body: str, part: str) -> str:
    """Every sentence or table row of the source that holds a figure the note lacks goes under the note, word for word. A table row brings
    the table's caption and first row along. So no figure of the part is lost, whatever the writer left out."""
    if not missing_figures(body, part):
        return body
    have, out, caption, head = set(figures(body)), [], "", ""
    for ln in (x.strip() for x in part.splitlines()):
        if not ln:
            continue
        row = ln.count("|") >= 2
        if not row:
            head = ""
        elif not head:
            head = ln
        new = [u for u in ([ln] if row else _SENTENCE.split(ln)) if any(f not in have for f in figures(u))]
        if new and row and ln != head:
            new = [x for x in (caption, head) if x and x not in out[-40:]] + new
        out += [x for x in new if x not in out[-40:]]
        if not row:
            caption = ln if len(ln) <= 200 else ""
    return body.rstrip() + "\n\n" + FIGURES_HEAD + "\n\n" + "\n".join(x if x.count("|") >= 2 else "- " + x for x in out)


# ---- the checker ----------------------------------------------------------------------------------------------------------------------
def numbers_not_in(claims: str, source: str) -> list:
    """Numbers of the note that do not stand in the source as written. A hint for the checker, not a verdict: a rounded or converted number,
    or one the source spells out, is listed too."""
    def nums(s):
        return [x.replace(",", "") for x in _FIGURE.findall((s or "").translate(_THAI_DIGITS))]
    joined = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?!\d))", "", source or "")      # 1 600 is 1,600
    have = set(nums(source)) | set(nums(joined))
    return [x for x in dict.fromkeys(nums(re.sub(r"(?m)^\s*\d+[.)]\s", "", claims or ""))) if x not in have][:12]


def claims(body: str) -> str:
    """The part of a note that is judged: without quotes (code proved them), figures copied by code, uses, search words and the source."""
    core = _ADDED.split(body or "", maxsplit=1)[0].rstrip()
    core = re.split(r"(?m)^#{1,3}\s*(?:Use for\b|Source\b)", core)[0]
    core = re.sub(r"(?m)^\W*Thai search words:.*$", "", core)
    return "\n".join(ln for ln in core.splitlines() if not _QUOTE.match(ln)).strip() or body


def check_prompt(title: str, source: str, part: str, body: str, before: str = "") -> str:
    said = claims(body)
    odd = numbers_not_in(said, before + "\n" + part)
    return (
        "Check the quality of a 'knowledge summary' before it goes into the library. Source: «%s» (%s)\n" % (title, source)
        + ("End of the part before this one (context only, NOT text that had to be summarised: use it to see whom, which kind, which place and "
           "which trial this part is about):\n" + before + "\n\n" if before else "")
        + "Source text:\n%s\n\nThe summary an AI wrote:\n%s\n\n" % (part, said[:12000])
        + "Rules: it must fit the source text and must not make up numbers, statistics or names that are not in the source (common basic knowledge "
        "of the topic is allowed · rounding a number of the source, such as 0.552 to 0.55, is not made up · the name, publisher or address of this "
        "source itself is not made up). Before you answer that something is not in the source, search the source once more.\n"
        + ("The system did not find these numbers in the source as written: %s. Check each one: if it is no rounding, no converted unit or year, and "
           "no number the source writes as a word, it is made up.\n" % ", ".join(odd) if odd else "")
        + "Answer ok=false only when: Key ideas make up a number or a specific fact that is not in the source, or it is off the topic, "
        "or it gives a number without an important condition of the source so that the meaning changes (a number of commercial breeds written as if "
        "for all), or it gives a number or result to a breed, group, place or trial that the source does not name (look at the part before too), "
        "or it is only loose general talk.\n"
        "Common mistakes that are easy to miss: one word of the summary turns the meaning round or changes who it is about (crossbred → native, more → "
        "less, hot → cold) while all numbers are right. Read the words as they are really written; do NOT assume the writer meant the right thing. "
        "How to check: take the points of Key ideas one by one, find the source sentence each one rests on, and compare 4 things: who/kind/breed/group · "
        "direction (rise-fall, more-less, highest-lowest, before-after, should-should not, hot-cold, dry-wet) · number and unit · place/condition. "
        "One of them turned round or another one than in the source = ok=false, even when the numbers are right. "
        "Numbers in tables: compare every cell with the source (which row, which column), but write only the cells that differ into check. "
        "Shortening, leaving out details or a broader word that is not wrong is no reason to refuse.\n"
        'Answer with JSON only: {"check": "point by point, as short as possible: 1) <key words of the source sentence, its own language, at most 12 '
        'words> = same or differs: <what>; 2) ...", "ok": true/false, "reason": "if ok=false: the wrong words of the summary and what the source '
        'says, at most 1 sentence"}. If everything is as in the source, ok=true.')


_VERDICT = re.compile(r'^\s*(?:```(?:json)?\s*)?\{\s*(?:"check"\s*:\s*"(?:[^"\\]|\\.)*"\s*,\s*)?"ok"\s*:\s*(true|false)\b', re.I)
_LATE_VERDICT = re.compile(r'"\s*,\s*"ok"\s*:\s*(true|false)\b', re.I)      # quotes copied into "check" without escaping break the JSON
_REASON = re.compile(r'"reason"\s*:\s*"((?:[^"\\]|\\.)*)', re.S)


def verdict(answer: str):
    """(ok, reason), or None when the answer holds no verdict: no answer is never a pass."""
    m = re.search(r"\{.*\}", answer or "", re.S)
    try:
        obj = json.loads(m.group(0)) if m else None
    except ValueError:
        obj = None
    if isinstance(obj, dict) and isinstance(obj.get("ok"), bool):
        return obj["ok"], str(obj.get("reason") or "")[:300]
    m = _VERDICT.match(answer or "")
    found = [m.group(1)] if m else _LATE_VERDICT.findall(answer or "")
    if not found:
        return None
    why = _REASON.findall(answer)
    return found[-1].lower() == "true", (why[-1] if why else "")[:300]


# ---- the file -------------------------------------------------------------------------------------------------------------------------
def render(title: str, topic: str, source: str, body: str, part: str, i: int, n: int, day: str) -> str:
    """The note as it stands on disk, with the original text of the part under it."""
    label = " (part %d of %d)" % (i, n) if n > 1 else ""
    own = re.sub(r"(?m)^#{1,3}\s+", "#### ", part.strip())        # its headings go down, so the search keeps it in one section
    return ('---\ntitle: "%s"\ntopic: %s\nsource: %s\nread: %s\n---\n\n# %s%s\n\n> Written by an AI from the source and checked by a second AI model. '
            'Open to correction. Source: %s\n\n%s\n\n%s\n\n%s\n' % ((title + label).replace('"', "'"), topic, source, day, title, label, source,
                                                                    body.strip(), SOURCE_HEAD, own))


def parse(text: str) -> tuple:
    """(head, body) of a note file."""
    m = re.match(r"---\r?\n(.*?)^---\r?\n?", text or "", re.S | re.M)
    if not m:
        return {}, text or ""
    head = {}
    for ln in m.group(1).splitlines():
        k, sep, v = ln.partition(":")
        if sep:
            head[k.strip().lower()] = v.strip().strip('"')
    return head, text[m.end():].lstrip("\n")


def set_search(text: str, on: bool) -> str:
    """The note with or without the line `search: off`; every other line stays as it was."""
    m = re.match(r"(---\r?\n)(.*?)(^---)", text or "", re.S | re.M)
    if not m:
        raise ValueError("no head (---) at the start of the note")
    return m.group(1) + re.sub(r"(?m)^search:.*\n", "", m.group(2)) + ("" if on else "search: off\n") + text[m.start(3):]
