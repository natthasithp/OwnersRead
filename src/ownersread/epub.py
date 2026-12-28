"""EPUB -> title and chapters as plain text.

An EPUB is a zip of XHTML pages with its own table of contents, so the chapters come from the book, not from guessing at headings.
Nothing is unpacked to disk, sizes are capped against a zip bomb, no entity is fetched from outside, a copy-protected book is refused.
"""
from __future__ import annotations

import html
import io
import logging
import posixpath
import re
import zipfile
from urllib.parse import unquote

from lxml import etree

LOG = logging.getLogger("ownersread.epub")
MAX_TOTAL = 80_000_000        # unpacked text files of one book
MAX_FILE = 20_000_000
MIN_PIECE = 200               # a shorter piece is a part heading: it goes in front of the next chapter
_BLOCK = {"p", "div", "section", "article", "li", "ul", "ol", "blockquote", "tr", "table", "pre", "dt", "dd", "dl", "figure",
          "figcaption", "aside", "hr", "header", "footer", "main", "center", "body"}
_SKIP = {"script", "style", "head", "svg", "math", "rt", "rp", "nav", "audio", "video"}
_FRONT = {"contents", "table of contents", "cover", "title page", "titlepage", "copyright", "copyright page",
          "the full project gutenberg license", "สารบัญ", "ปก", "หน้าปก", "about this digital edition",
          "เกี่ยวกับรุ่นดิจิทัลนี้", "เกี่ยวกับ", "ชื่อหน้า"}


# "Chapter IV", "บทที่ ๔": the book says itself which level its chapters are ("C. Strings" is not chapter 100)
_CHAPTER = re.compile(r"(?i)\s*(chapter|kapitel|chapitre|cap[ií]tulo|บทที่|ตอนที่|第)\s*[\dIVXLC๐-๙一二三四五六七八九十]")
_BACK = re.compile(r"(?i)\s*(appendi|bibliograph|references|foot ?notes|notes|glossary|index|conclusion|epilogue|afterword|"
                   r"ภาคผนวก|บรรณานุกรม|เชิงอรรถ|ดัชนี|บทส่งท้าย|บทสรุป)")


def is_epub(data: bytes) -> bool:
    """True = the bytes are an EPUB (a zip whose first member says so, or that holds META-INF/container.xml)."""
    if (data or b"")[:4] != b"PK\x03\x04":
        return False
    if b"application/epub+zip" in data[:200]:
        return True
    try:
        return "META-INF/container.xml" in zipfile.ZipFile(io.BytesIO(data)).namelist()
    except zipfile.BadZipFile as e:
        LOG.warning("is_epub: %s", type(e).__name__)
        return False


def _xml(raw: bytes):
    """Parse XHTML/XML leniently, without entities from outside. Named entities (&nbsp;) become characters first."""
    m = re.match(rb"\s*(?:\xef\xbb\xbf)?<\?xml[^>]*encoding=[\"']([\w.-]+)", raw[:300])
    enc = m.group(1).decode() if m else "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
    try:
        t = raw.decode(enc, "replace")
    except LookupError:
        t = raw.decode("utf-8", "replace")
    t = re.sub(r"^\ufeff?\s*<\?xml.*?\?>", "", t, count=1, flags=re.S)
    t = re.sub(r"<!DOCTYPE[^>\[]*(?:\[.*?\]\s*)?>", "", t, count=1, flags=re.S | re.I)
    t = re.sub(r"&(?!(?:amp|lt|gt|quot|apos);)(\w+);", lambda e: html.unescape(e.group(0)), t)
    return etree.fromstring(t.encode("utf-8"), etree.XMLParser(recover=True, resolve_entities=False, no_network=True,
                                                               encoding="utf-8"))


def _tag(el) -> str:
    return el.tag.rsplit("}", 1)[-1].lower() if isinstance(el.tag, str) else ""


def _all(root, name):
    return [e for e in root.iter() if _tag(e) == name] if root is not None else []


def _page_text(root, name: str, buf: list, marks: dict):
    """Append the page's text to buf and note where every id starts: marks["file#id"] = piece number."""
    body = (_all(root, "body") or [root])[0]
    stack = [(body, False)]
    while stack:                                       # no recursion: a badly nested page is thousands of levels deep
        el, done = stack.pop()
        if isinstance(el, str):
            buf.append(re.sub(r"\s+", " ", el))
            continue
        tag = _tag(el)
        if done:
            if tag in _BLOCK or re.fullmatch(r"h[1-6]", tag):
                buf.append("\n\n")
            elif tag in ("td", "th"):
                buf.append(" | ")
            continue
        for key in ("id", "name"):
            if el.get(key):
                marks.setdefault("%s#%s" % (name, el.get(key)), len(buf))
        if not tag or tag in _SKIP or (el.get("id") or "") in ("pg-header", "pg-footer") or "pagenum" in (el.get("class") or ""):
            for sub in el.iter() if tag else ():       # a contents entry may point inside: it starts here, with no text
                if sub.get("id"):
                    marks.setdefault("%s#%s" % (name, sub.get("id")), len(buf))
            continue
        if tag == "br":
            buf.append("\n")
        elif re.fullmatch(r"h[1-6]", tag):
            buf.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in _BLOCK:
            buf.append("\n\n" + ("- " if tag == "li" else ""))
        todo = [(el.text, False)] if el.text else []
        for ch in el:
            todo.append((ch, False))
            if ch.tail:
                todo.append((ch.tail, False))
        stack.append((el, True))
        stack.extend(reversed(todo))
    buf.append("\n\n")


def _clean(t: str) -> str:
    t = t.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "").replace("\u00a0", " ")
    t = t.replace("\u0e4d\u0e32", "\u0e33")            # Thai sara am written as two characters: search would miss the word
    t = "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines())
    t = re.sub(r"(?m)^(#+)\s*\n+(?=\S)", r"\1 ", t)     # "## " whose words sit in an inner block
    t = re.sub(r"(?m)^(?:#+|-)\s*$", "", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _toc(read, opf_dir: str, items: dict, spine_toc: str) -> list:
    """[(depth, title, "file#id" or "file")] from the EPUB 3 nav page, else the EPUB 2 toc.ncx."""
    def join(base, href):
        path, _, frag = unquote(href or "").partition("#")
        p = posixpath.normpath(posixpath.join(posixpath.dirname(base), path)) if path else base
        return p + ("#" + frag if frag else "")

    def words(el):
        return " ".join("".join(el.itertext()).split())
    out: list = []
    nav = next((i["path"] for i in items.values() if "nav" in i["props"].split()), "")
    if nav:
        root = read(nav)
        navs = _all(root, "nav")
        toc = next((n for n in navs if any(k.endswith("type") and "toc" in v.split() for k, v in n.attrib.items())), None)
        for a in _all(toc, "a"):
            depth = sum(1 for p in a.iterancestors() if _tag(p) == "ol")
            out.append((depth, words(a), join(nav, a.get("href"))))
    if len(out) < 2:
        ncx = items.get(spine_toc, {}).get("path") or next((i["path"] for i in items.values() if i["type"].endswith("ncx+xml")), "")
        points = _all(read(ncx), "navpoint") if ncx else []
        alt = []
        for p in points:
            label = next((c for c in p if _tag(c) == "navlabel"), None)
            src = next((c.get("src") for c in p if _tag(c) == "content"), "")
            depth = 1 + sum(1 for q in p.iterancestors() if _tag(q) == "navpoint")
            alt.append((depth, words(label) if label is not None else "", join(ncx, src)))
        out = alt if len(alt) > len(out) else out
    return [x for x in out if x[1] and x[2]]


def _cuts(toc: list, where, total: int) -> list:
    """[(position, title)] of the chapters: the shallowest level of the contents that gives pieces of readable size."""
    best: list = []
    named = [d for d, t, _h in toc if _CHAPTER.match(t)]
    stop = max(set(named), key=named.count) if len(named) >= 3 else 0
    for depth in sorted({d for d, _t, _h in toc}):
        cuts, seen = [], set()
        for d, title, href in toc:
            pos = where(href)
            if d <= depth and pos is not None and pos not in seen:
                seen.add(pos)
                cuts.append((pos, title))
        cuts.sort()
        best = cuts
        if stop and depth >= stop:
            num = [i for i, (_p, t) in enumerate(cuts) if _CHAPTER.match(t)]
            inside = [i for i in range(num[0], len(cuts)) if i not in num and not _BACK.match(cuts[i][1])]
            if sum(i < num[-1] for i in inside) > len(num):   # sections listed at the same level as their chapter
                best = [c for i, c in enumerate(cuts) if i not in inside]
            break
        sizes = sorted(b[0] - a[0] for a, b in zip(cuts, cuts[1:] + [(total, "")]))
        if not stop and len(cuts) >= 3 and sizes and sizes[-1] < 0.6 * total and sizes[len(sizes) // 2] < 80_000:
            break
    return best


def read_epub(data: bytes) -> dict:
    """{"ok", "title", "lang", "chapters": [(title, text)], "error"} · never raises."""
    out: dict = {"ok": False, "title": "", "lang": "", "chapters": [], "error": ""}
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = {i.filename: i for i in z.infolist()}
        budget = [MAX_TOTAL]

        def raw(path):
            info = names.get(path)
            if info is None:
                return b""
            if info.file_size > min(MAX_FILE, budget[0]):
                raise ValueError("file too large inside the EPUB")
            got = z.open(info).read(MAX_FILE + 1)      # the size in the zip header can lie
            budget[0] -= len(got)
            if len(got) > MAX_FILE or budget[0] < 0:
                raise ValueError("file too large inside the EPUB")
            return got

        def read(path):
            b = raw(path)
            return _xml(b) if b.strip() else None
        lock = raw("META-INF/encryption.xml")
        if "META-INF/rights.xml" in names or re.search(rb"xmlenc#(aes|kw-|rsa)|adept|readium.org/2014/01/lcp", lock):
            out["error"] = "copy-protected EPUB (DRM)"
            return out
        opf = next((e.get("full-path") for e in _all(read("META-INF/container.xml"), "rootfile")), "")
        pkg = read(opf)
        if pkg is None:
            out["error"] = "EPUB has no package file"
            return out
        for key, tag in (("title", "title"), ("lang", "language")):
            out[key] = next((" ".join("".join(e.itertext()).split()) for e in _all(pkg, tag) if "".join(e.itertext()).strip()), "")
        base = posixpath.dirname(opf)
        items = {e.get("id"): {"path": posixpath.normpath(posixpath.join(base, unquote(e.get("href") or ""))),
                               "type": (e.get("media-type") or "").lower(), "props": e.get("properties") or ""}
                 for e in _all(pkg, "item")}
        spine = _all(pkg, "spine")
        refs = [items[e.get("idref")] for e in _all(pkg, "itemref") if e.get("idref") in items]
        buf: list = []
        marks: dict = {}
        missing = 0
        pages = []
        for it in refs:
            if "html" not in it["type"] and "xml" not in it["type"]:
                continue
            root = read(it["path"])
            if root is None:
                missing += 1
                continue
            marks[it["path"]] = len(buf)
            pages.append((len(buf), ""))
            _page_text(root, it["path"], buf, marks)
        off = [0]
        for piece in buf:
            off.append(off[-1] + len(piece))
        whole = "".join(buf)
        toc = _toc(read, base, items, spine[0].get("toc") if spine else "")

        def where(href):
            n = marks.get(href, marks.get(href.split("#")[0]))
            return off[n] if n is not None else None
        cuts = _cuts(toc, where, len(whole)) if toc else []
        if len(cuts) < 2:                              # no usable contents: one piece per page of the book
            cuts = [(off[n], t) for n, t in pages]
        if cuts and cuts[0][0] > 0:
            cuts.insert(0, (0, ""))                    # text before the first entry is kept
        chapters, carry, carry_t = [], "", ""
        for i, (pos, title) in enumerate(cuts):
            text = _clean(whole[pos:cuts[i + 1][0] if i + 1 < len(cuts) else len(whole)])
            if title.lower().strip(" .") in _FRONT:
                continue
            if len(text) < MIN_PIECE:
                if text and title:
                    carry, carry_t = (carry + "\n\n" + text).strip(), title
                continue
            chapters.append((" · ".join(x for x in (carry_t, title) if x)[:160], (carry + "\n\n" + text).strip()))
            carry = carry_t = ""
        if carry and chapters:
            chapters[-1] = (chapters[-1][0], chapters[-1][1] + "\n\n" + carry)
        out.update(chapters=chapters, missing_pages=missing, ok=bool(chapters))
        if not chapters:
            out["error"] = "EPUB holds no text (pictures only?)"
    except Exception as e:                             # noqa: BLE001
        LOG.warning("read_epub: %s: %s", type(e).__name__, str(e)[:120])
        out["error"] = "EPUB unreadable (%s)" % type(e).__name__
    return out
