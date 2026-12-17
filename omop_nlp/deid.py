"""Desidentificación por reglas (pseudonimización de PHI antes del NLP).

Prototipo: patrones para identificadores habituales en informes españoles.
En producción combinar con un modelo NER de PHI entrenado localmente y
revisión humana por muestreo; nunca usar un servicio externo.
"""
import hashlib
import hmac
import re

_NAME = r"[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+(?:\s+(?:de\s+(?:la\s+)?)?[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+){0,3}"
PATTERNS = [
    ("PACIENTE", re.compile(r"(?P<pre>\b(?:Paciente|Nombre)\s*:\s*)" + _NAME)),
    ("MEDICO", re.compile(r"(?P<pre>\bDra?\.?\s+)" + _NAME)),
    ("NHC", re.compile(r"(?P<pre>\b(?:NHC|N\.H\.C\.|[Hh]istoria cl[ií]nica)\s*:?\s*)\d{5,10}\b")),
    ("DNI", re.compile(r"(?P<pre>)\b(?:\d{8}[A-HJ-NP-TV-Z]|[XYZ]\d{7}[A-Z])\b")),
    ("EMAIL", re.compile(r"(?P<pre>)\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("TELEFONO", re.compile(r"(?P<pre>)(?<!\d)(?:\+34\s?)?[6789]\d{2}\s?\d{3}\s?\d{3}(?!\d)")),
]


def deidentify(text: str):
    counts = {}
    for label, rx in PATTERNS:
        def repl(m, label=label):
            counts[label] = counts.get(label, 0) + 1
            return f"{m.group('pre')}[{label}]"
        text = rx.sub(repl, text)
    return text, counts


def pseudonym(value: str, salt: bytes) -> str:
    """Identificador estable e irreversible sin la sal (que no sale del entorno)."""
    return hmac.new(salt, value.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
