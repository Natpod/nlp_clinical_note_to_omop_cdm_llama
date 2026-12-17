"""Extracción de RELACIONES entre entidades (reglas en español + LLM local opcional).

Tipos (orientación origen -> destino, siempre la misma, sea cual sea el orden en el texto):

  indication      fármaco -> diagnóstico que trata     «HTA en tratamiento con enalapril»,
                                                        «paracetamol 1 g cada 8 h si fiebre»
  adverse_effect  fármaco -> diagnóstico que provoca   «hemorragia digestiva secundaria a ibuprofeno»,
                                                        «el ibuprofeno le provocó hemorragia digestiva»
  due_to          diagnóstico -> diagnóstico causa     «fiebre secundaria a neumonía»

Las reglas sólo relacionan menciones VECINAS (consecutivas) dentro de la misma frase y miran
el texto que hay entre ellas (normalizado sin tildes); son deliberadamente conservadoras:
precisión antes que cobertura. Una coordinación («con enalapril y amlodipino») extiende la
relación al elemento coordinado. Nunca se relaciona una mención negada.

Las relaciones viajan al staging (stg_relation) referenciando menciones; el writer de cada
versión del CDM decide cómo materializarlas (en v5.4: FACT_RELATIONSHIP, en las dos direcciones).
"""
import re
from dataclasses import dataclass

from .textutil import fold, sentence_spans

TYPES = ("indication", "adverse_effect", "due_to")
_ART = r"(?:\s+(?:el|la|los|las|un|una|su))?"
_ADJ_CAUSE = r"(?:secundari|debid|asociad|inducid|atribuid|relacionad|provocad|causad)[oa]s?"

# (tipo, dominio izquierdo, dominio derecho, patrón sobre el texto ENTRE las dos menciones,
#  invertir: True si el origen de la relación es la mención de la derecha)
RULES = [
    ("R1", "indication", "Condition", "Drug",
     re.compile(r"\s*,?\s*(?:en tratamiento(?: habitual| cronico)? con|en tto\.? con|tratad[oa]s? con|"
                r"controlad[oa]s? con|que trata con)" + _ART + r"\s*"), True),
    ("R3", "adverse_effect", "Condition", "Drug",
     re.compile(r"\s*,?\s*(?:" + _ADJ_CAUSE + r" (?:a|al|por|con)|por toma de|tras (?:la )?toma de|por)" + _ART + r"\s*"),
     True),
    ("R4", "adverse_effect", "Drug", "Condition",
     re.compile(r"\s*,?\s*(?:que\s+)?(?:le\s+)?(?:produce|provoca|causa|causo|provoco|ha producido|ha provocado|"
                r"desencadena|desencadeno|ha desencadenado)" + _ART + r"\s*"), False),
    ("R5", "due_to", "Condition", "Condition",
     re.compile(r"\s*,?\s*(?:" + _ADJ_CAUSE + r" (?:a|al)|por|en (?:el )?contexto de)" + _ART + r"\s*"), False),
]
# Indicación fármaco -> diagnóstico: entre ambos puede haber posología («1 g cada 8 h»), por eso
# el patrón se ancla al FINAL del texto intermedio y éste no puede ser largo.
R2 = re.compile(r"(?:^|\s)(?:para(?:\s+(?:el\s+)?control\s+de)?|si(?:\s+presenta)?|en caso de|"
                r"como tratamiento de|por)" + _ART + r"\s*$")
R2_MAX_GAP = 40
COORD = re.compile(r"\s*(?:,|y|e|o)\s*")


@dataclass
class Relation:
    head: object       # Mention origen
    tail: object       # Mention destino
    type: str
    trigger: str       # texto que activó la relación (para revisión)
    method: str = "rule"


def _sentence_of(spans, pos):
    for i, (s, e) in enumerate(spans):
        if s <= pos < e:
            return i
    return -1


def _eligible(m):
    return m.concept_id and m.domain in ("Condition", "Drug") and not m.negated


def extract_relations(text, mentions):
    """mentions: menciones de la nota (con contexto ya aplicado). Devuelve [Relation]."""
    folded = fold(text).lower()
    spans = sentence_spans(text)
    ms = sorted((m for m in mentions if m.concept_id and m.domain in ("Condition", "Drug", "Measurement")),
                key=lambda m: (m.start, m.end))
    out, seen = [], set()

    def add(head, tail, typ, trig, rule):
        key = (id(head), id(tail), typ)
        if key not in seen:
            seen.add(key)
            out.append(Relation(head, tail, typ, f"{rule}:{trig.strip()}"))

    def coordinated(i, domain):
        """Menciones coordinadas a partir de ms[i] («enalapril y amlodipino»)."""
        res = [ms[i]]
        while i + 1 < len(ms) and ms[i + 1].domain == domain and \
                COORD.fullmatch(folded[ms[i].end:ms[i + 1].start]) and \
                _sentence_of(spans, ms[i].start) == _sentence_of(spans, ms[i + 1].start):
            i += 1
            res.append(ms[i])
        return [m for m in res if _eligible(m)]

    for i in range(len(ms) - 1):
        a, b = ms[i], ms[i + 1]
        if not (_eligible(a) and _eligible(b)):
            continue
        if _sentence_of(spans, a.start) != _sentence_of(spans, b.start):
            continue
        between = folded[a.end:b.start]
        for rule, typ, da, db, rx, invert in RULES:
            if (a.domain, b.domain) == (da, db) and rx.fullmatch(between):
                for t in coordinated(i + 1, b.domain):
                    if typ == "indication" and t.status == "stopped":
                        continue
                    head, tail = (t, a) if invert else (a, t)
                    add(head, tail, typ, between, rule)
                break
        else:
            if (a.domain, b.domain) == ("Drug", "Condition") and len(between) <= R2_MAX_GAP and \
                    a.status != "stopped" and R2.search(between):
                for t in coordinated(i + 1, "Condition"):
                    add(a, t, "indication", R2.search(between).group(0), "R2")
    return out


# --- LLM local (opcional) ---------------------------------------------------------------
PROMPT = """Eres un sistema de extracción de relaciones clínicas. Te doy un informe en español y una lista
NUMERADA de entidades ya detectadas en él. Devuelve SOLO un array JSON con las relaciones que el texto
afirma explícitamente entre esas entidades:
[{{"head": <número>, "tail": <número>, "type": "indication|adverse_effect|due_to"}}]
- indication: head es un fármaco y tail el diagnóstico que trata.
- adverse_effect: head es un fármaco y tail el problema que provoca.
- due_to: head es un diagnóstico y tail el diagnóstico que lo causa.
No inventes entidades ni relaciones negadas o hipotéticas. Si no hay ninguna, responde [].

Entidades:
{entities}

Informe:
\"\"\"{note}\"\"\""""
_LLM_DOMAINS = {"indication": ("Drug", "Condition"), "adverse_effect": ("Drug", "Condition"),
                "due_to": ("Condition", "Condition")}


def llm_prompt(text, mentions):
    cands = [m for m in mentions if _eligible(m)]
    lines = "\n".join(f"{i}. «{m.text}» ({m.domain})" for i, m in enumerate(cands))
    return PROMPT.format(entities=lines, note=text), cands


def ground_relations(items, cands, existing=()):
    """Valida las relaciones propuestas por el LLM: índices válidos, tipos y dominios coherentes.
    El LLM sólo elige ENTRE menciones ya ancladas: no puede crear entidades ni conceptos."""
    have = {(id(r.head), id(r.tail), r.type) for r in existing}
    out = []
    for it in items:
        try:
            h, t, typ = int(it["head"]), int(it["tail"]), str(it["type"]).strip().lower()
        except (KeyError, TypeError, ValueError):
            continue
        if typ not in _LLM_DOMAINS or not (0 <= h < len(cands)) or not (0 <= t < len(cands)) or h == t:
            continue
        head, tail = cands[h], cands[t]
        if (head.domain, tail.domain) != _LLM_DOMAINS[typ] or (id(head), id(tail), typ) in have:
            continue
        have.add((id(head), id(tail), typ))
        out.append(Relation(head, tail, typ, "llm", method="llm"))
    return out
