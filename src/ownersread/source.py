"""An address or a file -> the text of the document: PDF, EPUB, web page, plain text or Markdown.

Only addresses on the public internet are opened, also after a redirect. A site whose robots.txt keeps AI readers out is not read, and neither is
a page that says it may not be used with AI. A block page, a catalogue page or undecoded bytes never pass as the document.
"""
from __future__ import annotations

import html as _html
import io
import ipaddress
import logging
import os
import re
import socket
import subprocess
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser

from . import epub
from .model import AGENT

LOG = logging.getLogger("ownersread.source")
MAX_BYTES = 40_000_000
MIN_TEXT = 200
THAI = re.compile("[\u0e00-\u0e7f]")


NO_AI_SITES = ("openstax.org", "schoolofmotion.com", "docs.blender.org")      # their terms keep AI out


class SourceError(RuntimeError):
    """The document cannot be read; the message says why. `final` = trying again another day does not help."""

    def __init__(self, why: str, final: bool = False):
        super().__init__(why)
        self.final = final


@dataclass
class Document:
    title: str
    text: str
    chapters: list = field(default_factory=list)      # [(title, text)] when the book brings its own


# ---- getting the bytes ----------------------------------------------------------------------------------------------------------------
def not_public(url: str) -> str:
    """Why this address is not opened, "" = it may be. Every address the name stands for must be a public one."""
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return "not a http(s) address"
    try:
        found = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError as e:
        return "the name cannot be looked up (%s)" % type(e).__name__
    bad = [f[4][0] for f in found if not ipaddress.ip_address(f[4][0].split("%")[0]).is_global]
    return "an address inside a private network" if bad else ""


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        why = not_public(newurl)
        if why:
            raise urllib.error.URLError("redirect refused: " + why)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _ascii(url: str) -> str:
    p = urllib.parse.urlsplit(url.strip())
    return urllib.parse.urlunsplit((p.scheme, p.netloc, urllib.parse.quote(p.path, safe="/%:@!$&'()*+,;=~"),
                                    urllib.parse.quote(p.query, safe="=&%+/?:,;@!$'()*~"), ""))


def download(url: str, limit: int = MAX_BYTES, timeout: float = 60, headers=None) -> tuple:
    """(bytes, charset or "") of a public address."""
    u = _ascii(url)
    why = not_public(u)
    if why:
        raise SourceError(why, final=why.startswith(("not a", "an address")))
    try:
        with urllib.request.build_opener(_Redirect).open(urllib.request.Request(u, headers={"User-Agent": AGENT, **(headers or {})}), timeout=timeout) as r:
            data = r.read(limit + 1)
            charset = r.headers.get_content_charset() or ""
    except urllib.error.HTTPError as e:
        raise SourceError("HTTP %d" % e.code, final=e.code in (404, 410)) from None
    except (OSError, ValueError) as e:
        raise SourceError("the page did not answer (%s)" % type(e).__name__) from None
    if len(data) > limit:
        raise SourceError("larger than %d MB" % (limit // 1_000_000), final=True)
    return data, charset


_AI_BOTS = re.compile(r"(?i)gptbot|ccbot|claude|anthropic|google-extended|perplexity|bytespider|cohere|ai2bot|"
                      r"applebot-extended|meta-external|chatgpt|oai-search|ownersread")
_ROBOTS: dict = {}


def robots_forbid(robots: str, path: str) -> bool:
    """Does this robots.txt keep an AI reader away from the path? A group named after an AI bot counts, and `*`."""
    if not (robots or "").strip():
        return False
    from protego import Protego
    rules, url = Protego.parse(robots), "https://robots.local" + (path or "/")
    named = {a.strip() for a in re.findall(r"(?im)^\s*user-agent\s*:\s*([^#\n]+)", robots) if _AI_BOTS.search(a)}
    return any(not rules.can_fetch(url, a) for a in named) or not rules.can_fetch(url, "*")


def forbidden(url: str) -> bool:
    p = urllib.parse.urlsplit(_ascii(url))
    host = "%s://%s" % (p.scheme, p.netloc)
    if host not in _ROBOTS:
        try:
            _ROBOTS[host] = download(host + "/robots.txt", limit=1_000_000, timeout=15)[0].decode("utf-8", "replace")
        except SourceError as e:
            LOG.info("%s/robots.txt: %s, taken as no rules", host, e)
            _ROBOTS[host] = ""
    return robots_forbid(_ROBOTS[host], (p.path or "/") + ("?" + p.query if p.query else ""))


_AI_BAN = re.compile(
    r"(?is)(?:may not|must not|shall not|cannot|can not|not be|prohibit\w*|forbid\w*|not permitted)"
    r"[^.\n]{0,90}(?:train\w*|ingest\w*|scrap\w*|text and data mining|data mining)"
    r"[^.\n]{0,90}(?:language models?|\bLLMs?\b|\bA\.?I\b|artificial intelligence|machine learning|generative)"
    r"|(?:no|without)\s+(?:AI|LLM)\s+training"
    r"|ห้าม[^\n]{0,40}(?:ปัญญาประดิษฐ์|\bAI\b|เอไอ)")


def ai_ban(text: str) -> str:
    """The sentence with which a document forbids its use with AI, "" = none."""
    m = _AI_BAN.search(text or "")
    return " ".join(m.group(0).split())[:160] if m else ""


# ---- reading the kinds ----------------------------------------------------------------------------------------------------------------
def line_flow(text: str):
    """How often a line that stops inside a sentence goes on in the next one (0..1), None = too few such lines to tell.
    Two printed columns read as one break this."""
    rows = [x for x in (" ".join(ln.split()) for ln in (text or "").splitlines()) if len(x) > 25]
    cont = [bool(re.match(r"[a-z(\d]", b)) for a, b in zip(rows, rows[1:]) if re.search(r"[a-z,]-?$", a)]
    return sum(cont) / len(cont) if len(cont) > 40 else None


def _pypdf(data: bytes) -> tuple:
    import pypdf
    try:
        doc = pypdf.PdfReader(io.BytesIO(data))
        return "\n\n".join(p.extract_text() or "" for p in doc.pages), str((doc.metadata or {}).get("/Title") or "")
    except Exception as e:  # noqa: BLE001 - a broken PDF raises anything
        raise SourceError("PDF unreadable (%s)" % type(e).__name__, final=True) from None


def read_pdf(data: bytes, command=()) -> tuple:
    """(text, title). With a command of yours, its text is taken unless pypdf keeps printed columns apart better and loses nothing."""
    if command:
        with tempfile.NamedTemporaryFile(suffix=".pdf") as fh:
            fh.write(data)
            fh.flush()
            try:
                r = subprocess.run([a.replace("{file}", fh.name) for a in command], capture_output=True, timeout=300, check=True)
            except (OSError, subprocess.SubprocessError) as e:
                raise SourceError("the PDF command failed (%s)" % type(e).__name__) from None
        text, title = r.stdout.decode("utf-8", "replace"), ""
        try:
            other, title = _pypdf(data)
            was, now = line_flow(text) if len(text) < 600_000 else None, line_flow(other)
            if was is not None and was <= 0.85 and now is not None and now >= was + 0.05 and len(other) >= 0.95 * len(text):
                text = other
        except SourceError as e:
            LOG.info("pypdf beside the PDF command: %s", e)
    else:
        text, title = _pypdf(data)
    text = "\n".join(" ".join(ln.split()) for ln in text.replace("\f", "\n\n").splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) < MIN_TEXT:
        raise SourceError("the PDF holds no text (scanned pages?)", final=True)
    return text, " ".join(title.split())


_NAV = ("skip to content", "keyboard shortcut", "go to accessibility", "cookie", "subscribe", "sign in", "log in", "newsletter", "privacy policy",
        "terms of use", "follow us", "share this", "download pdf", "table of contents")


def _tidy(text: str) -> str:
    """Without the short lines of a page's menu."""
    out = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if s in ("Contents", "Highlights", "Close", "Menu", "Search") or (len(s) < 80 and any(b in s.lower() for b in _NAV)):
            continue
        out.append(s)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def read_html(html: str) -> str:
    import trafilatura
    text = trafilatura.extract(html, include_comments=False, include_tables=True, favor_precision=True) or ""
    if len(text.strip()) <= 500:
        text = trafilatura.extract(html, output_format="markdown", include_comments=False, include_tables=True) or ""
    return _tidy(text)


_BLOCK = ("checking your browser", "just a moment", "access denied", "attention required", "403 forbidden", "404 not found", "page not found",
          "are you a robot", "security check", "too many requests", "verify you are human", "captcha", "error 403", "error 404", "service unavailable",
          "request rejected", "temporary unavailability", "aggressive automated scraping", "your support id is", "unusual traffic")


def not_the_document(text: str) -> str:
    """Why this text is not the document, "" = it is fine."""
    t = (text or "").strip()
    low = t.lower()
    if low.startswith("%pdf-") or low[:20000].count("endobj") >= 3 or t[:3000].count("\ufffd") > 30:
        return "undecoded bytes"
    head = t[:20000]
    if t and sum(c.isalpha() or c.isspace() or unicodedata.category(c)[0] in "PNMS" for c in head) < 0.9 * len(head):
        return "unreadable characters"
    if "bookreader item preview" in low[:2000] or "borrow this book" in low[:3000]:
        return "a catalogue page, not the book"
    if len(t) < 3000:
        for b in _BLOCK:
            if b in low:
                return "a block page (%s)" % b
    return "" if len(t) >= MIN_TEXT else "almost no text"


# ---- titles ---------------------------------------------------------------------------------------------------------------------------
class _Head(HTMLParser):
    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.meta, self.title, self._in = {}, "", False
        end = html.lower().find("</head>")
        self.feed(html[:end] if end > 0 else html[:200_000])

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): v or "" for k, v in attrs}
        if tag == "meta":
            key = (a.get("name") or a.get("property") or "").strip().lower()
            if key and a.get("content", "").strip():
                self.meta.setdefault(key, " ".join(a["content"].split()))
        self._in = tag == "title" or (self._in and tag == "meta")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in = False

    def handle_data(self, data):
        if self._in:
            self.title += data


def html_title(html: str) -> str:
    """citation_title (scholarly pages), else og:title, dc.title or <title> without the site's name at the end."""
    h = _Head(html)
    if h.meta.get("citation_title"):
        return h.meta["citation_title"][:200]
    t = next((h.meta[k] for k in ("og:title", "dc.title", "twitter:title") if h.meta.get(k)), "") or " ".join(h.title.split())
    for sep in (" | ", " - ", " – ", " — ", " :: ", " · "):
        if sep in t:
            head, tail = t.rsplit(sep, 1)
            if len(tail.split()) <= 4 and len(head.split()) >= 2:
                return head.strip()[:200]
    return t[:200]


_GENERIC = {"introduction", "faq", "faqs", "view", "articles", "article", "guide", "content", "contents", "management", "page", "home", "index", "untitled",
            "document", "overview", "abstract", "summary", "synopsis", "methods", "results", "discussion", "download", "report", "reports", "news", "en",
            "th", "pdf", "references", "table of contents", "authors", "authors:", "key points", "full text links", "search resources", "file size",
            "fao knowledge repository"}


def junk_title(t: str) -> bool:
    """An id, an address, one generic word, a block page, undecoded letters, a file name."""
    t = " ".join((t or "").split())
    low = t.lower()
    if not re.search(r"[A-Za-z\u0e00-\u0e7f]{3,}", t) or "http" in low or "www." in low or low.startswith(("microsoft word", "microsoft powerpoint")):
        return True
    good = sum(1 for c in t if c.isspace() or unicodedata.category(c)[0] in "LMN" or c in ".,:;-–()'\"/&%?!")
    if any(b in low for b in _BLOCK) or low in _GENERIC or "\ufffd" in t or good / len(t) < 0.85 or low.rsplit(".", 1)[-1] in ("doc", "docx", "pdf", "indd", "ppt"):
        return True
    if len(THAI.findall(t)) >= 8:                                 # Thai has no spaces between words
        return False
    if re.match(r"\d+(\.\d+)*\.?\s", t) and len(t.split()) <= 4 and not re.match(r"(19|20)\d\d\s|\d+ CFR\b", t):
        return True                                               # "1. Introduction"
    if re.match(r"(?i)(front |back )?cover\b[\sIVX\d+,_-]*\w?$", t):
        return True                                               # a print file: "Cover I+IV-E"
    return len(t.split()) == 1 or len(t.split()) <= 2 and bool(re.search(r"\d", t))


def title_from_name(where: str) -> str:
    """The last speaking piece of the address or file name."""
    bits = [urllib.parse.unquote(x) for x in urllib.parse.urlsplit(where).path.split("/") if x.strip()]
    for b in reversed(bits):
        b = re.sub(r"[-_+]+", " ", re.sub(r"(?i)\.(html?|php|aspx?|jsp|pdf|epub|md|txt)$", "", b)).strip()
        if b and not re.fullmatch(r"[\d\W]+", b):
            return b[:80]
    return (urllib.parse.urlsplit(where).netloc or "document")[:80]


def title_stands_in(title: str, text: str) -> bool:
    """80% of the title's words, or of its 4-letter runs in Thai, stand in the text."""
    def squash(x):
        return re.sub(r"[\W_]+", "", (x or "").lower())
    hay = squash(text)
    t = squash(title)
    bits = [t[i:i + 4] for i in range(0, max(1, len(t) - 3), 2)] if THAI.search(title or "") else \
        [w for w in re.findall(r"\w+", (title or "").lower()) if len(w) > 2]
    return bool(bits) and sum(squash(b) in hay for b in bits) >= 0.8 * len(bits)


# ---- the document ---------------------------------------------------------------------------------------------------------------------
_LANDING = re.compile(r"/handle/|/items?/[0-9a-f-]{8}|/record/|/ebooks?/|/books?/")


def _file_of(url: str) -> str:
    """The download page of a DSpace repository -> the file itself."""
    return re.sub(r"^https?://([^/]+)/bitstreams/([0-9a-f-]{36})/download$", r"https://\1/server/api/core/bitstreams/\2/content", url)


def _best(where: str, text: str, *titles) -> str:
    m = re.search(r"(?m)^#{1,3}\s+(.+)$", text)
    for t in (*titles, m.group(1).strip() if m else ""):
        if t and not junk_title(t):
            return " ".join(t.split())[:120]
    return title_from_name(where)


def _from_bytes(where: str, data: bytes, charset: str, pdf_command) -> tuple:
    """(Document or None, html or "")"""
    if data.lstrip()[:5] == b"%PDF-":
        text, title = read_pdf(data, pdf_command)
        return Document(_best(where, text, title), text), ""
    if epub.is_epub(data):
        book = epub.read_epub(data)
        if not book["ok"]:
            raise SourceError(book["error"], final=True)
        text = "\n\n".join(b for _t, b in book["chapters"])
        return Document(_best(where, "", book["title"]), text, book["chapters"]), ""
    if b"\0" in data[:4000] and data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        raise SourceError("a kind of file that is not read here (PDF, EPUB, web page, text)", final=True)
    enc = charset or (re.search(rb"(?i)charset=[\"']?([\w-]+)", data[:3000]) or [b"", b"utf-8"])[1].decode()
    try:
        s = data.decode(enc, "replace")
    except LookupError:
        s = data.decode("utf-8", "replace")
    if re.search(r"(?i)<(?:!doctype html|html|body|head)\b", s[:5000]):
        return None, s
    return Document(_best(where, s), re.sub(r"\r\n?", "\n", s).strip()), ""


def read(where: str, pdf_command=(), fallback_reader: str = "") -> Document:
    """The whole document at this address or path. Raises SourceError."""
    if not re.match(r"(?i)https?://", where):
        try:
            with open(os.path.expanduser(where), "rb") as fh:
                data = fh.read(MAX_BYTES + 1)
        except OSError as e:
            raise SourceError("cannot read the file (%s)" % type(e).__name__, final=True) from None
        if len(data) > MAX_BYTES:
            raise SourceError("larger than %d MB" % (MAX_BYTES // 1_000_000), final=True)
        doc, html = _from_bytes(where, data, "", pdf_command)
        text = read_html(html) if html else ""
        doc = doc or Document(_best(where, text, html_title(html)), text)
    else:
        host = (urllib.parse.urlsplit(where).hostname or "").lower()
        if any(host == s or host.endswith("." + s) for s in NO_AI_SITES):
            raise SourceError("the terms of this site forbid its use with AI", final=True)
        if forbidden(where):
            raise SourceError("robots.txt of this site keeps AI readers out", final=True)
        doc, html, why = None, "", ""
        try:
            doc, html = _from_bytes(where, *download(_file_of(where)), pdf_command)
        except SourceError as e:
            if e.final or not fallback_reader:
                raise
            why = str(e)
        if doc is None:
            text = read_html(html) if html else ""
            if not_the_document(text) and fallback_reader:
                LOG.info("%s: asked the fallback reader (%s)", where, why or "too little text")
                data, cs = download(fallback_reader.rstrip("/") + "/" + where, headers={"X-Return-Format": "html"})
                html = html or data.decode(cs or "utf-8", "replace")
                text = read_html(data.decode(cs or "utf-8", "replace"))
            doc = _behind(where, html, text, pdf_command) or Document(_best(where, text, html_title(html)), text)
    why = not_the_document(doc.text)
    if why:
        raise SourceError("not the document: " + why)
    ban = ai_ban(doc.text)
    if ban:
        raise SourceError("the document forbids its use with AI: " + ban, final=True)
    return doc


def _behind(url: str, html: str, text: str, pdf_command):
    """A repository page holds an abstract and links: the EPUB it links to, or the PDF it declares, when that is clearly the document."""
    head = _Head(html)
    title = html_title(html)
    link = re.search(r"""(?i)href\s*=\s*["']([^"'<>]+\.epub[\w.]{0,12}(?:\?[^"'<>]*)?)["']""", html) if _LANDING.search(url) else None
    pdf = head.meta.get("citation_pdf_url", "") if len(text) <= 8000 or re.search(r"/handle/|/items?/[0-9a-f-]{8}|/record/", url) else ""
    for u, floor in ((urllib.parse.urljoin(url, _html.unescape(link.group(1))) if link else "", 0.9), (_file_of(pdf), 2)):
        if not u.startswith(("http://", "https://")) or forbidden(u):
            continue
        try:
            doc, _ = _from_bytes(u, *download(u), pdf_command)
        except SourceError as e:
            LOG.info("%s behind %s: %s", u, url, e)
            continue
        if doc and len(doc.text) > floor * len(text):
            doc.title = title if not junk_title(title) else doc.title
            return doc
    return None


# ---- a book split over web pages ------------------------------------------------------------------------------------------------------
_PAGE = re.compile(r"(?i)^(?P<stem>.*?[a-z_-])?(?P<num>\d{1,3}|\d[a-z])\.(?P<ext>html?|pdf)$")
_SKIP = re.compile(r"(?i)^\W*(table of contents|contents|back cover|cover|bibliography|references|index|acknowledge?ments?"
                   r"|next|previous|prev|top|home|title page)\W*$")


def split_page(url: str) -> tuple:
    """(folder, stem, [where its contents page may be]) of a page named like one chapter of a book, () = it is not.
    chapter-03.html · FAO's <code>03.htm with the contents at <code>00.htm"""
    m = re.match(r"^(https?://[^?#]+/)([^/?#]+)$", url or "")
    n = _PAGE.match(m.group(2)) if m else None
    if n and re.match(r"(?i)https?://(?:www\.)?fao\.org/", url):
        code = m.group(1).rstrip("/").rsplit("/", 1)[-1]
        if not m.group(2).lower().startswith(code.lower()):
            return ()
        return m.group(1), code, [m.group(1) + c + "00.htm" for c in dict.fromkeys((code, code.lower()))]
    if not n or not re.search(r"(?i)(chapter|chap|ch|part|section|sec)[-_]?$", n.group("stem") or ""):
        return ()
    return m.group(1), n.group("stem"), [m.group(1), m.group(1) + "index.html"]


def chapter_links(html: str, base: str, folder: str, stem: str) -> list:
    """[(address, label)] of the book's own pages linked from its contents page, in book order."""
    out, seen = [], {base.lower()}
    for href, text in re.findall(r"""(?is)<a\b[^>]*?href\s*=\s*["']?([^"'\s>]+)[^>]*>(.*?)</a>""", html or ""):
        u = urllib.parse.urljoin(base, _html.unescape(href)).split("#")[0].split("?")[0]
        label = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", text)).split())[:120]
        name = u.rsplit("/", 1)[-1]
        if (not u.lower().startswith(folder.lower()) or "/" in u[len(folder):] or not name.lower().startswith(stem.lower())
                or not _PAGE.match(name) or u.lower() in seen or not label or _SKIP.match(label)):
            continue
        seen.add(u.lower())
        out.append((u, label))
    return out


def whole_book(url: str) -> dict:
    """{"title", "pages": [(address, label)]} when the page is one chapter of a book split over web pages, else {}."""
    found = split_page(url)
    for contents in found[2] if found else ():
        try:
            if forbidden(contents):
                continue
            data, cs = download(contents, limit=8_000_000)
        except SourceError as e:
            LOG.info("%s: %s", contents, e)
            continue
        html = data.decode(cs or "utf-8", "replace")
        pages = chapter_links(html, contents, found[0], found[1])
        if len(pages) >= 3:
            title = html_title(html)
            return {"title": "" if junk_title(title) else title, "pages": pages}
    return {}
