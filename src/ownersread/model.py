"""Calls to the models you bring: any service that speaks the OpenAI chat and embeddings format."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request

LOG = logging.getLogger("ownersread.model")
AGENT = "OwnersRead/0.1 (+https://github.com/natthasithp/OwnersRead)"
_LAST: dict = {}
_LOCK = threading.Lock()


class ModelError(RuntimeError):
    """No answer from a model: busy, refused, down or too slow."""


def _wait_turn(step: dict) -> None:
    """Keeps `gap_s` seconds between two calls to the same model, over all threads."""
    gap = float(step.get("gap_s") or 0)
    if gap <= 0:
        return
    key = (step["url"], step["model"])
    with _LOCK:
        at = max(time.monotonic(), _LAST.get(key, 0.0))
        _LAST[key] = at + gap
    time.sleep(max(0.0, at - time.monotonic()))


def _post(step: dict, path: str, body: dict, timeout: float) -> dict:
    headers = {"Content-Type": "application/json", "User-Agent": AGENT}
    name = step.get("key_env")
    if name:
        if not os.environ.get(name):
            raise ModelError("the variable %s is empty" % name)
        headers["Authorization"] = "Bearer " + os.environ[name]
    data = json.dumps({**body, **(step.get("extra") or {})}).encode("utf-8")
    tries = 1 + int(step.get("retries", 0))
    for n in range(tries):
        _wait_turn(step)
        try:
            with urllib.request.urlopen(urllib.request.Request(step["url"].rstrip("/") + path, data=data, headers=headers), timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and n + 1 < tries:                     # busy for a minute, not used up
                time.sleep(30)
                continue
            raise ModelError("%s: HTTP %d" % (step["model"], e.code)) from None
        except (OSError, ValueError) as e:
            raise ModelError("%s: %s" % (step["model"], type(e).__name__)) from None
    raise ModelError(step["model"])


def chat(step: dict, prompt: str, system: str = "", max_tokens: int = 1000, temperature: float = 0.0, timeout: float = 180) -> str:
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    d = _post(step, "/chat/completions", {"model": step["model"], "messages": msgs, "max_tokens": max_tokens, "temperature": temperature},
              float(step.get("timeout") or timeout))
    try:
        return d["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ModelError("%s: an answer without a message" % step["model"]) from None


def first(steps: list, prompt: str, usable=str.strip, **kw):
    """The first usable answer of the models in turn, else None. usable(text) -> the value to return, or something empty."""
    for step in steps or []:
        try:
            got = usable(chat(step, prompt, **kw))
        except ModelError as e:
            LOG.warning("%s", e)
            continue
        if got:
            return got
        LOG.warning("%s: no usable answer", step["model"])
    return None


def embed(step: dict, texts: list, timeout: float = 60) -> list:
    """One vector for each text, in order. Raises ModelError when one is missing or has another length."""
    out: list = []
    size, dims = int(step.get("batch") or 32), int(step["dimensions"])
    for i in range(0, len(texts), size):
        part = [t[:8000] for t in texts[i:i + size]]
        rows = _post(step, "/embeddings", {"model": step["model"], "input": part}, float(step.get("timeout") or timeout)).get("data") or []
        got = [r.get("embedding") for r in sorted(rows, key=lambda r: r.get("index", 0))]
        if len(got) != len(part) or any(len(v or []) != dims for v in got):
            raise ModelError("%s: %d of %d vectors, or not %d long" % (step["model"], len(got), len(part), dims))
        out += got
    return out
