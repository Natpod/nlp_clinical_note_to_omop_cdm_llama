import re
import unicodedata

TOKEN_RE = re.compile(r"\w+")


def fold(s: str) -> str:
    """Minúsculas y sin acentos, conservando la LONGITUD (los offsets siguen valiendo)."""
    out = []
    for c in s:
        base = unicodedata.normalize("NFD", c)[0]
        low = base.lower()
        out.append(low if len(low) == 1 else base)
    return "".join(out)


_SENT_RE = re.compile(r"(?<!\d)\.|\.(?!\d)|\n|;")  # no cortar decimales "7.8"


def sentence_spans(text: str):
    spans, start = [], 0
    for m in _SENT_RE.finditer(text):
        if m.start() > start:
            spans.append((start, m.start()))
        start = m.end()
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def parse_number(s: str) -> float:
    return float(s.replace(",", "."))
