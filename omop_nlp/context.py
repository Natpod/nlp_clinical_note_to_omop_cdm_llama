"""Contexto clínico tipo NegEx/ConText adaptado a español.

Para cada mención determina: negación, sujeto (paciente/familiar), certeza,
temporalidad y estado del fármaco, usando disparadores dentro de la oración
y una ventana de tokens, cortada por terminadores ('pero', 'aunque'...).
"""
import re

from .textutil import TOKEN_RE, fold, sentence_spans

# (frase, categoría, dirección, ventana_en_tokens)
TRIGGERS = [
    *[(t, "neg", "pre", 8) for t in ["no", "ni", "niega", "sin", "se descarta", "descarta", "descartado",
                                      "descartada", "negativo para", "ausencia de", "libre de"]],
    *[(t, "neg", "post", 3) for t in ["descartado", "descartada", "negativo", "negativa", "ausente"]],
    *[(t, "unc", "pre", 6) for t in ["posible", "probable", "sospecha de", "compatible con", "descartar",
                                      "valorar", "dudoso", "dudosa", "probablemente"]],
    ("si", "unc", "pre", 1),
    *[(t, "unc", "post", 5) for t in ["a descartar", "a estudio", "en estudio"]],
    *[(t, "fam", "pre", 6) for t in ["madre", "padre", "hermano", "hermana", "hermanos", "abuelo",
                                      "abuela", "tio", "tia", "familiar", "familiares"]],
    *[(t, "hist", "pre", 4) for t in ["antecedente de", "antecedentes de", "historia de"]],
    *[(t, "hist", "post", 4) for t in ["en la infancia", "previo", "previa", "resuelto", "resuelta"]],
    *[(t, "stop", "pre", 3) for t in ["suspender", "suspende", "se suspende", "retirar", "se retira"]],
]
TERMINATORS = ["pero", "aunque", "sin embargo", "salvo", "excepto"]
_TRIG = [(tuple(TOKEN_RE.findall(t)), cat, d, w, t) for t, cat, d, w in TRIGGERS]
_TERM = [tuple(TOKEN_RE.findall(t)) for t in TERMINATORS]
_HACE_ANOS = re.compile(r"\bhace \d+ anos\b")


def _find(seq, sub):
    k = len(sub)
    return [i for i in range(len(seq) - k + 1) if tuple(seq[i:i + k]) == sub]


def _hits(tokens, direction):
    """Devuelve {categoria: (distancia, frase)} con el disparador más cercano."""
    best = {}
    for sub, cat, d, w, phrase in _TRIG:
        if d != direction:
            continue
        for i in _find(tokens, sub):
            dist = len(tokens) - (i + len(sub)) if direction == "pre" else i
            if dist <= w and (cat not in best or dist < best[cat][0]):
                best[cat] = (dist, phrase)
    return best


def apply_context(text, mentions, sections_lookup):
    folded = fold(text)
    sents = sentence_spans(text)
    for m in mentions:
        s0, s1 = next(((s, e) for s, e in sents if s <= m.start < e), (0, len(text)))
        left = TOKEN_RE.findall(folded[s0:m.start])
        right = TOKEN_RE.findall(folded[m.end:s1])
        for t in _TERM:   # recortar ámbito en terminadores
            pos = _find(left, t)
            if pos:
                left = left[pos[-1] + len(t):]
            pos = _find(right, t)
            if pos:
                right = right[:pos[0]]
        pre, post = _hits(left, "pre"), _hits(right, "post")
        hits = {**post, **pre}
        for cat in set(pre) & set(post):
            hits[cat] = min(pre[cat], post[cat])
        m.section = sections_lookup(m.start)
        if m.domain == "Measurement" and m.value is not None:
            hits.pop("neg", None); hits.pop("unc", None)
        if "neg" in hits and "unc" in hits:     # gana el disparador más cercano
            hits.pop("unc" if hits["neg"][0] <= hits["unc"][0] else "neg")
        m.negated = "neg" in hits
        if "unc" in hits:
            m.certainty = "uncertain"
        if "fam" in hits or m.section == "antecedentes_familiares":
            m.subject = "family"
        if "hist" in hits or _HACE_ANOS.search(folded[s0:s1]):
            m.historical, m.temporal = True, "past"
        elif m.section == "antecedentes_personales":
            m.temporal = "past"
        if "stop" in hits and m.domain == "Drug":
            m.status = "stopped"
        m.triggers = sorted(f"{c}:{p}" for c, (_, p) in hits.items())
    return mentions
