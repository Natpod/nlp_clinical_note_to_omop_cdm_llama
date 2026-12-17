"""Carga de vocabulario OMOP en formato Athena (TSV) y construcción del lexicón.

Funciona igual con el subconjunto demo que con la descarga completa de Athena:
la carga es en streaming y filtra por dominio/vocabulario para no cargar millones
de conceptos innecesarios en memoria.
"""
import csv
import hashlib
import os
import sys
from dataclasses import dataclass

from .textutil import TOKEN_RE, fold

csv.field_size_limit(sys.maxsize)
LEXICON_DOMAINS = ("Condition", "Drug", "Measurement")


@dataclass(frozen=True)
class LexEntry:
    source_concept_id: int
    concept_id: int          # concepto estándar (tras "Maps to")
    domain: str
    surface: str
    case_sensitive: bool


def _read(path):
    with open(path, encoding="utf-8", newline="") as f:
        yield from csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)


class Vocabulary:
    def __init__(self, vocab_dir, vocabularies=None, synonym_languages=None):
        self.dir = vocab_dir
        self.concepts = {}
        allowed_vocabs = set(vocabularies) if vocabularies else None
        for r in _read(os.path.join(vocab_dir, "CONCEPT.csv")):
            if r.get("invalid_reason"):
                continue
            if allowed_vocabs and r["vocabulary_id"] not in allowed_vocabs and r["standard_concept"] != "S":
                continue
            r["concept_id"] = int(r["concept_id"])
            self.concepts[r["concept_id"]] = r
        self.maps_to = {}
        for r in _read(os.path.join(vocab_dir, "CONCEPT_RELATIONSHIP.csv")):
            if r["relationship_id"] == "Maps to" and not r.get("invalid_reason"):
                a, b = int(r["concept_id_1"]), int(r["concept_id_2"])
                if a in self.concepts:
                    self.maps_to.setdefault(a, b)
        self.synonyms = {}
        langs = {int(x) for x in synonym_languages} if synonym_languages else None
        path = os.path.join(vocab_dir, "CONCEPT_SYNONYM.csv")
        if os.path.exists(path):
            for r in _read(path):
                cid = int(r["concept_id"])
                if cid in self.concepts and (langs is None or int(r["language_concept_id"]) in langs):
                    self.synonyms.setdefault(cid, []).append(r["concept_synonym_name"])

        # Tablas RELATIONSHIP y DOMAIN (estándar en la descarga de Athena): resuelven los
        # concept_id de tipos de relación y de dominios para FACT_RELATIONSHIP.
        self.relationships, self.domains = {}, {}
        rpath = os.path.join(vocab_dir, "RELATIONSHIP.csv")
        if os.path.exists(rpath):
            for r in _read(rpath):
                self.relationships[r["relationship_id"]] = {**r, "relationship_concept_id": int(r["relationship_concept_id"])}
        dpath = os.path.join(vocab_dir, "DOMAIN.csv")
        if os.path.exists(dpath):
            for r in _read(dpath):
                self.domains[r["domain_id"]] = {**r, "domain_concept_id": int(r["domain_concept_id"])}

    # --- consultas -----------------------------------------------------
    def standard_for(self, cid: int) -> int:
        c = self.concepts.get(cid)
        if c is None:
            return 0
        if c["standard_concept"] == "S":
            return cid
        return self.maps_to.get(cid, 0)

    def domain(self, cid: int) -> str:
        c = self.concepts.get(cid)
        return c["domain_id"] if c else ""

    def name(self, cid: int) -> str:
        c = self.concepts.get(cid)
        return c["concept_name"] if c else ""

    def relationship_concept_id(self, relationship_id):
        r = self.relationships.get(relationship_id)
        return r["relationship_concept_id"] if r else None

    def domain_concept_id(self, domain_id):
        d = self.domains.get(domain_id)
        return d["domain_concept_id"] if d else None

    def checksum(self) -> str:
        h = hashlib.sha256()
        for fn in sorted(os.listdir(self.dir)):
            if fn.endswith(".csv"):
                with open(os.path.join(self.dir, fn), "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
        return h.hexdigest()

    # --- lexicón ---------------------------------------------------------
    def build_lexicon(self, domains=LEXICON_DOMAINS):
        return Lexicon(self, domains)


class Lexicon:
    def __init__(self, vocab: Vocabulary, domains):
        self.entries = {}
        self.max_len = 1
        for cid, c in vocab.concepts.items():
            std = vocab.standard_for(cid)
            if not std or vocab.domain(std) not in domains:
                continue
            for name in [c["concept_name"]] + vocab.synonyms.get(cid, []):
                self.add(name, cid, std, vocab.domain(std))

    def add(self, name, source_cid, std_cid, domain):
        key = tuple(TOKEN_RE.findall(fold(name)))
        if not key:
            return
        # Abreviaturas cortas (HTA, FC, Hb, DM2...) sólo con su capitalización exacta
        cs = len(name.replace(" ", "")) <= 3
        e = LexEntry(source_cid, std_cid, domain, name, cs)
        lst = self.entries.setdefault(key, [])
        if e not in lst:
            lst.append(e)
        self.max_len = max(self.max_len, len(key))

    def lookup_exact(self, surface: str):
        key = tuple(TOKEN_RE.findall(fold(surface)))
        for e in self.entries.get(key, []):
            if not e.case_sensitive or surface.replace(" ", "") == e.surface.replace(" ", ""):
                return e
        return None
