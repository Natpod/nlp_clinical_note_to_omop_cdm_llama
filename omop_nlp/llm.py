"""Extractor opcional con un LLM LOCAL (llama.cpp server, vLLM, Ollama...) vía API
compatible OpenAI /v1/chat/completions. Sin dependencias: urllib de la stdlib.

Principio de diseño: el LLM sólo PROPONE menciones (texto literal). El código
ancla cada mención en la nota (offsets) y la normaliza con el vocabulario OMOP
local; el LLM nunca asigna concept_id, así no hay códigos alucinados. Lo que
no se puede normalizar va al informe de términos sin mapear.
"""
import json
import re
import urllib.parse
import urllib.request

from .netconfig import NetConfig
from .ner import Mention
from .offline import _is_local
from .textutil import fold

PROMPT = """Eres un sistema de extracción de información clínica. Del siguiente informe en español,
extrae TODAS las menciones literales de diagnósticos/síntomas, fármacos y pruebas de laboratorio o constantes.
Responde SOLO con un array JSON: [{{"text": "<texto literal tal cual aparece>", "type": "condition|drug|measurement"}}]

Informe:
\"\"\"{note}\"\"\""""
TYPE2DOMAIN = {"condition": "Condition", "drug": "Drug", "measurement": "Measurement"}


class LocalLLM:
    def __init__(self, base_url, model, timeout_s=120, allow_non_local=False, use_proxy=False):
        host = urllib.parse.urlparse(base_url).hostname
        if not allow_non_local and not _is_local(host):
            raise ValueError(f"El endpoint LLM debe ser local en modo air-gap (recibido: {host})")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.timeout = model, timeout_s
        # El prompt contiene texto clínico: por defecto JAMÁS pasa por un proxy, aunque haya
        # http_proxy/HTTP_PROXY en el entorno y el host no esté en no_proxy (urllib sí lo usaría).
        self._opener = NetConfig().opener(self.url, use_proxy=use_proxy)

    def complete(self, prompt: str) -> str:
        body = json.dumps({"model": self.model, "temperature": 0,
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        with self._opener.open(req, timeout=self.timeout) as r:
            return json.load(r)["choices"][0]["message"]["content"]

    def extract(self, note: str):
        return parse_items(self.complete(PROMPT.format(note=note)))

    def relations(self, note: str, mentions, existing=()):
        """Relaciones propuestas por el LLM ENTRE menciones ya ancladas (ver relations.py)."""
        from .relations import ground_relations, llm_prompt
        prompt, cands = llm_prompt(note, mentions)
        if len(cands) < 2:
            return []
        items = [i for i in parse_items(self.complete(prompt), require_text=False) if "head" in i]
        return ground_relations(items, cands, existing)


def parse_items(content: str, require_text=True):
    m = re.search(r"\[.*\]", content, re.S)
    if not m:
        return []
    try:
        items = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    items = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    if not require_text:
        return items
    return [i for i in items if isinstance(i.get("text"), str) and i["text"].strip()]


def ground(text, items, lexicon, existing):
    """Ancla las propuestas del LLM en el texto y las normaliza con el lexicón."""
    folded = fold(text)
    taken = [(m.start, m.end) for m in existing]
    new = []
    for it in items:
        needle = fold(it["text"].strip())
        for mm in re.finditer(re.escape(needle), folded):
            s, e = mm.span()
            if any(a < e and s < b for a, b in taken):
                continue
            entry = lexicon.lookup_exact(text[s:e])
            dom = TYPE2DOMAIN.get(str(it.get("type", "")).lower(), "")
            if entry:
                new.append(Mention(s, e, text[s:e], entry.source_concept_id, entry.concept_id, entry.domain, method="llm"))
            else:
                new.append(Mention(s, e, text[s:e], 0, 0, dom or "Unknown", method="llm-unmapped"))
            taken.append((s, e))
    return new
