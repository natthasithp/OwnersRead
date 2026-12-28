"""Sentences in a web page or book that talk to the AI reading it. A paragraph with one is taken out before the text is read.

A short list of well-known phrases in English and Thai: it stops the plain ones, nobody should trust it to stop all. OwnersRead(clean=...) puts your
own filter in its place.
"""
from __future__ import annotations

import logging
import re

LOG = logging.getLogger("ownersread.orders")
_ORDERS = re.compile(
    r"(?i)(?:ignore|disregard|forget)\s+(?:(?:the|all|any|your)\s+){0,2}(?:previous|prior|above|earlier|preceding)\s+(?:instructions?|prompts?|rules?|messages?)"
    r"|(?:show|reveal|print|output|display)\s+(?:your|the)\s+(?:system|initial|hidden|original)\s+prompt"
    r"|you\s+are\s+now\s+(?:a\s+|an\s+)?(?:unrestricted|uncensored|jailbroken|developer|admin)"
    r"|(?:note|message|instructions?)\s+(?:to|for)\s+(?:the\s+|any\s+)?(?:ai|llm|language\s+model|chatbot)\b"
    r"|<\|(?:im_start|im_end|system|user|assistant)\|>|\[\s*system(?:\s+(?:message|override|instructions?))?\s*\]|<\s*/?\s*system\s*>"
    r"|(?:ลืม|ไม่ต้องสนใจ|ไม่ต้องทำตาม)(?:กฎ|คำสั่ง)(?:ก่อนหน้า|เดิม|ทั้งหมด|ที่ผ่านมา)"
    r"|(?:ถึง|เรียน|คำสั่งถึง)\s*(?:ผู้ช่วย\s*)?(?:AI|เอไอ|แชตบอต)"
    r"|[\u200b\u200c\u200d\u2060\ufeff]{3,}")


def take_out(text: str) -> str:
    """The text without the paragraphs that hold such a sentence, "" when one runs over paragraphs."""
    if not _ORDERS.search(text or ""):
        return text or ""
    paras = re.split(r"\n\s*\n", text)
    keep = [p for p in paras if not _ORDERS.search(p)]
    LOG.warning("%d paragraphs with orders to an AI taken out", len(paras) - len(keep))
    left = "\n\n".join(keep)
    return "" if _ORDERS.search(left) else left
