"""Shared Unicode rules for captions, selection and publishing."""

import re
import unicodedata

ABBREVIATIONS = {
    "mr.",
    "mrs.",
    "ms.",
    "dr.",
    "prof.",
    "sr.",
    "jr.",
    "st.",
    "vs.",
    "etc.",
    "e.g.",
    "i.e.",
    "u.s.",
    "u.k.",
}


def sentence_end(text: str) -> bool:
    word = text.strip().split()[-1].strip("\"'”’)]」』】）").casefold() if text.strip() else ""
    return word.endswith((".", "!", "?", "。", "！", "？", "।", "॥", "…")) and word not in ABBREVIATIONS


def letters(text: str, keep: str = "", separator: str = "") -> str:
    return "".join(
        c if c in keep or unicodedata.category(c)[0] in "LNM" else separator
        for c in unicodedata.normalize("NFKC", text)
    )


def text_key(text: str) -> str:
    return " ".join(letters(text.casefold(), separator=" ").split())


def normalize_tags(tags, *, limit=500, max_count=None, excluded=()):
    out = []
    seen = set(excluded)
    total = 0
    for item in tags:
        tag = re.sub(r"\s+", " ", str(item or "").strip().lstrip("#").strip())
        key = unicodedata.normalize("NFKC", tag).casefold()
        if not tag or key in seen:
            continue
        cost = len(tag) + bool(out)
        if total + cost > limit or (max_count is not None and len(out) >= max_count):
            break
        out.append(tag)
        seen.add(key)
        total += cost
    return out, total
