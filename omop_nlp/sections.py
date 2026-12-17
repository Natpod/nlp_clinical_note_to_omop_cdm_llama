import re

from .textutil import fold

SECTIONS = {
    "motivo de consulta": "motivo", "motivo de ingreso": "motivo",
    "antecedentes personales": "antecedentes_personales",
    "antecedentes familiares": "antecedentes_familiares",
    "enfermedad actual": "enfermedad_actual", "anamnesis": "enfermedad_actual",
    "exploracion fisica": "exploracion", "exploracion": "exploracion",
    "pruebas complementarias": "pruebas", "analitica": "analitica",
    "evolucion": "evolucion",
    "juicio clinico": "diagnostico", "diagnostico": "diagnostico",
    "diagnostico principal": "diagnostico", "diagnosticos": "diagnostico",
    "tratamiento": "tratamiento", "tratamiento al alta": "tratamiento", "plan": "tratamiento",
}
_HDR = re.compile(r"^[ \t]*([^\W\d_][^\W\d_ ]*(?: [^\W\d_]+){0,3})[ \t]*:", re.M)


def find_sections(text: str):
    """Devuelve [(inicio, fin, clave)] para las cabeceras conocidas."""
    folded = fold(text)
    heads = [(m.start(), SECTIONS[m.group(1).strip()]) for m in _HDR.finditer(folded)
             if m.group(1).strip() in SECTIONS]
    out = []
    for i, (s, key) in enumerate(heads):
        e = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        out.append((s, e, key))
    return out


def section_at(sections, pos):
    for s, e, k in sections:
        if s <= pos < e:
            return k
    return ""
