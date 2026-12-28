"""settings.json -> a checked Settings object. Keys never stand in the file, only the names of the variables that hold them."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

JOBS = ("writer", "checker", "translator", "reranker", "embedder")
EXAMPLE = {
    "library": "library",
    "reader": {"name": "", "about": ""},
    "languages": ["English", "Thai"],
    "models": {
        "writer": [{"url": "https://api.example.com/v1", "model": "a-model", "key_env": "WRITER_KEY"}],
        "checker": [{"url": "https://api.example.org/v1", "model": "another-model", "key_env": "CHECKER_KEY", "gap_s": 6.5}],
        "translator": [{"url": "https://api.example.com/v1", "model": "a-model", "key_env": "WRITER_KEY", "timeout": 6}],
        "reranker": [{"url": "https://api.example.com/v1", "model": "a-model", "key_env": "WRITER_KEY", "timeout": 15}],
        "embedder": [{"url": "https://api.example.com/v1", "model": "bge-m3", "key_env": "WRITER_KEY", "dimensions": 1024}],
    },
    "search": {"url": "http://localhost:7700", "key_env": "MEILI_MASTER_KEY", "index": "ownersread"},
}
STEP_KEYS = {"url", "model", "key_env", "timeout", "gap_s", "retries", "extra", "dimensions", "batch"}


class SettingsError(ValueError):
    """Something in settings.json is missing or wrong; the message says what."""


@dataclass
class Settings:
    library: str
    models: dict
    search: dict
    name: str = ""
    about: str = ""
    languages: list = field(default_factory=lambda: ["English"])
    pdf_command: list = field(default_factory=list)      # ["tool", "text", "{file}"]: prints the text of a PDF · empty = pypdf
    fallback_reader: str = ""                            # e.g. "https://r.jina.ai/": sees the address of a page this computer cannot read
    workers: int = 1                                     # parts written at the same time
    parts_per_visit: int = 24                            # parts of one source in one run, so a long book does not hold up the others
    max_parts: int = 400                                 # guard against a broken file; a longer source is marked as cut

    @property
    def thai(self) -> bool:
        return "Thai" in self.languages


def load(path: str) -> Settings:
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except OSError as e:
        raise SettingsError("cannot read %s (%s)" % (path, type(e).__name__)) from None
    except ValueError as e:
        raise SettingsError("%s is not valid JSON: %s" % (path, e)) from None
    return check(raw, os.path.dirname(os.path.abspath(path)))


def check(raw: dict, base: str = ".") -> Settings:
    known = {"library", "reader", "languages", "models", "search", "pdf_command", "fallback_reader", "workers", "parts_per_visit", "max_parts"}
    odd = set(raw) - known
    if odd:
        raise SettingsError("unknown settings: %s" % ", ".join(sorted(odd)))
    langs = raw.get("languages") or ["English"]
    if langs[0] != "English" or set(langs) - {"English", "Thai"}:
        raise SettingsError('languages is ["English"] or ["English", "Thai"]: notes are written in English')
    models = raw.get("models") or {}
    if set(models) - set(JOBS):
        raise SettingsError("unknown jobs in models: %s" % ", ".join(sorted(set(models) - set(JOBS))))
    for job, steps in models.items():
        for s in steps:
            if set(s) - STEP_KEYS or not s.get("url") or not s.get("model"):
                raise SettingsError("models.%s: every step needs url and model, and knows only %s" % (job, ", ".join(sorted(STEP_KEYS))))
    for job in ("writer", "checker", "embedder"):
        if not models.get(job):
            raise SettingsError("models.%s is missing" % job)
    if len(models["embedder"]) != 1 or not models["embedder"][0].get("dimensions"):
        raise SettingsError("models.embedder is one model, with its dimensions: vectors of two models cannot be compared")
    same = {(s["url"], s["model"]) for s in models["writer"]} & {(s["url"], s["model"]) for s in models["checker"]}
    if same:
        raise SettingsError("the checker must be another model than the writer (%s)" % ", ".join(m for _u, m in sorted(same)))
    search = raw.get("search") or {}
    if not search.get("url"):
        raise SettingsError("search.url is missing: the address of your Meilisearch")
    who = raw.get("reader") or {}
    return Settings(library=os.path.join(base, os.path.expanduser(raw.get("library") or "library")), models=models,
                    search={"index": "ownersread", **search}, name=who.get("name", ""), about=who.get("about", ""), languages=langs,
                    **{k: raw[k] for k in ("pdf_command", "fallback_reader", "workers", "parts_per_visit", "max_parts") if k in raw})
