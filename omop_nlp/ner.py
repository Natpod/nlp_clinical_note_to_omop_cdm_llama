"""Reconocimiento de entidades: diccionario (lexicón OMOP) + reglas de valores/posología."""
import re
from dataclasses import dataclass, field
from typing import Optional

from .textutil import TOKEN_RE, fold, parse_number, sentence_spans

SBP, DBP = 3004249, 3012888

# Unidad por defecto si la nota no la explicita (prototipo; en producción, tabla curada)
DEFAULT_UNITS = {3004410: 8554, SBP: 8876, DBP: 8876, 3027018: 8541, 3025315: 9529,
                 3020891: 586323, 3016723: 8840, 3000963: 8713, 40762499: 8554, 3028437: 8840}
UNIT_MAP = {"%": 8554, "mmhg": 8876, "lpm": 8541, "/min": 8541, "x'": 8541, "kg": 9529,
            "ºc": 586323, "°c": 586323, "mg/dl": 8840, "g/dl": 8713}
ROUTES = [(r"\b(?:vo|v\.o\.|oral|via oral)\b", 4132161), (r"\b(?:iv|i\.v\.|intravenos[oa])\b", 4171047),
          (r"\b(?:sc|s\.c\.|subcutane[oa])\b", 4142048), (r"\b(?:inhalad[oa]|inhalaciones|inhalacion)\b", 45956874)]


@dataclass
class Mention:
    start: int
    end: int
    text: str
    source_concept_id: int
    concept_id: int
    domain: str
    method: str = "dictionary"
    section: str = ""
    negated: bool = False
    subject: str = "patient"
    certainty: str = "certain"
    temporal: str = "present"
    historical: bool = False
    status: str = ""
    value: Optional[float] = None
    unit_source: str = ""
    unit_concept_id: int = 0
    sig: str = ""
    route_source: str = ""
    route_concept_id: int = 0
    dose_unit: str = ""
    triggers: list = field(default_factory=list)

    @property
    def assertion(self) -> str:
        if self.subject != "patient":
            return "family"
        if self.negated:
            return "negated"
        if self.certainty != "certain":
            return "uncertain"
        if self.historical:
            return "history"
        return "present"


def dictionary_match(text, lexicon):
    folded = fold(text)
    toks = [(m.start(), m.end(), m.group()) for m in TOKEN_RE.finditer(folded)]
    out, i = [], 0
    while i < len(toks):
        hit = None
        for L in range(min(lexicon.max_len, len(toks) - i), 0, -1):
            cands = lexicon.entries.get(tuple(t[2] for t in toks[i:i + L]))
            if not cands:
                continue
            s, e = toks[i][0], toks[i + L - 1][1]
            gaps = [text[toks[j][1]:toks[j + 1][0]] for j in range(i, i + L - 1)]
            if any(g.strip(" -") for g in gaps):       # no cruzar puntuación
                continue
            surface = text[s:e]
            for c in cands:
                if c.case_sensitive and surface.replace(" ", "") != c.surface.replace(" ", ""):
                    continue
                hit = (L, c, s, e)
                break
            if hit:
                break
        if hit:
            L, c, s, e = hit
            out.append(Mention(s, e, text[s:e], c.source_concept_id, c.concept_id, c.domain))
            i += L
        else:
            i += 1
    return out


_VALUE = re.compile(r"^\s*(?:de|:|=)?\s*(\d{1,4}(?:[.,]\d{1,3})?)(?!\s*/\s*\d)\s*"
                    r"(%|mm\s?hg|lpm|/min|x'|kg|[º°]\s?c|mg/dl|g/dl)?", re.I)
_BP = re.compile(r"\b(TA|PA|T\.A\.|tensi[oó]n arterial|presi[oó]n arterial)\s*:?\s*(\d{2,3})\s*/\s*(\d{2,3})(\s*mm\s?hg)?", re.I)


def _unit(u):
    return UNIT_MAP.get(re.sub(r"\s", "", u.lower()), 0) if u else 0


def attach_values(text, mentions):
    for m in mentions:
        if m.domain != "Measurement":
            continue
        v = _VALUE.match(text[m.end:m.end + 40])
        if v:
            m.value = parse_number(v.group(1))
            m.unit_source = v.group(2) or ""
            m.unit_concept_id = _unit(m.unit_source) or DEFAULT_UNITS.get(m.concept_id, 0)


def blood_pressure(text):
    out = []
    for b in _BP.finditer(text):
        unit = (b.group(4) or "").strip()
        for cid, val in ((SBP, b.group(2)), (DBP, b.group(3))):
            out.append(Mention(b.start(), b.end(), b.group(0), cid, cid, "Measurement", method="regex",
                               value=float(val), unit_source=unit, unit_concept_id=8876))
    return out


_DOSE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(mg|g|mcg|µg|ui|ml)\b(?!/)", re.I)


def attach_posology(text, mentions):
    drugs = sorted([m for m in mentions if m.domain == "Drug"], key=lambda m: m.start)
    sents = sentence_spans(text)
    for k, m in enumerate(drugs):
        send = next((e for s, e in sents if s <= m.start < e), len(text))
        stop = min(send, drugs[k + 1].start if k + 1 < len(drugs) else len(text))
        seg = text[m.end:stop].strip(" ,")
        m.sig = (m.text + " " + seg).strip()
        d = _DOSE.search(seg)
        if d:
            m.dose_unit = d.group(2)
        fseg = fold(seg)
        for rx, cid in ROUTES:
            r = re.search(rx, fseg)
            if r:
                m.route_source, m.route_concept_id = seg[r.start():r.end()], cid
                break


_CANDIDATE_DRUG = re.compile(r"\b([^\W\d_]{5,})\s+\d+(?:[.,]\d+)?\s*(?:mg|g|mcg|µg|ui|ml)\b(?!/)", re.I)


def unmapped_drug_candidates(text, mentions):
    """Términos con aspecto de fármaco ('X 20 mg') que el lexicón no reconoce -> curación de vocabulario."""
    taken = [(m.start, m.end) for m in mentions]
    out = []
    for c in _CANDIDATE_DRUG.finditer(text):
        s, e = c.span(1)
        if not any(a <= s < b for a, b in taken):
            out.append(Mention(s, e, c.group(1), 0, 0, "Drug", method="regex-candidate"))
    return out
