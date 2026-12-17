#!/usr/bin/env python3
"""Reduce la descarga completa de Athena a lo que usa el pipeline (lado conectado, antes del bundle).

Conserva:
  * conceptos ESTÁNDAR válidos de los dominios útiles (y, en RxNorm, sólo Ingredient,
    que es el nivel al que el lexicón normaliza los fármacos),
  * conceptos NO estándar (p.ej. CIE-10-ES, abreviaturas LOCAL_ES) que "Maps to" a uno conservado,
  * relaciones "Maps to" y sinónimos (es/en) de esos conceptos.
Suele bajar de varios GB a decenas/cientos de MB.

Uso: python3 tools/filter_athena.py /ruta/athena /ruta/salida [--extra-vocab LOCAL_ES ...]
"""
import argparse
import csv
import os
import shutil
import sys

csv.field_size_limit(sys.maxsize)
KEEP_DOMAINS = {"Condition", "Drug", "Measurement", "Observation", "Unit", "Route", "Gender",
                "Visit", "Type Concept", "Procedure"}
DRUG_CLASSES = {"Ingredient"}
LANGS = {"4182511", "4180186"}


def rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        r = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        yield next(r)
        yield from r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--source-vocabs", nargs="*", default=["ICD10", "ICD10CM", "CIE10ES", "LOCAL_ES", "SNOMED"],
                    help="vocabularios no estándar a conservar si mapean a un estándar conservado")
    a = ap.parse_args()
    os.makedirs(a.dst, exist_ok=True)

    it = rows(os.path.join(a.src, "CONCEPT.csv")); hdr = next(it); ix = {c: i for i, c in enumerate(hdr)}
    std, nonstd = set(), {}
    for r in it:
        if r[ix["invalid_reason"]]:
            continue
        cid, dom = r[ix["concept_id"]], r[ix["domain_id"]]
        if r[ix["standard_concept"]] == "S" and dom in KEEP_DOMAINS:
            if dom == "Drug" and r[ix["concept_class_id"]] not in DRUG_CLASSES:
                continue
            std.add(cid)
        elif r[ix["vocabulary_id"]] in a.source_vocabs:
            nonstd[cid] = True
    print(f"estándar conservados: {len(std)}")

    it = rows(os.path.join(a.src, "CONCEPT_RELATIONSHIP.csv")); rh = next(it); rx = {c: i for i, c in enumerate(rh)}
    rels, keep = [], set(std)
    for r in it:
        if r[rx["relationship_id"]] != "Maps to" or r[rx["invalid_reason"]]:
            continue
        c1, c2 = r[rx["concept_id_1"]], r[rx["concept_id_2"]]
        if c2 in std and (c1 in std or c1 in nonstd):
            rels.append(r); keep.add(c1)
    print(f"conceptos totales: {len(keep)}, relaciones Maps to: {len(rels)}")

    def write(name, header, data):
        with open(os.path.join(a.dst, name), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n", escapechar="\\")
            w.writerow(header); w.writerows(data)

    it = rows(os.path.join(a.src, "CONCEPT.csv")); next(it)
    write("CONCEPT.csv", hdr, (r for r in it if r[ix["concept_id"]] in keep))
    write("CONCEPT_RELATIONSHIP.csv", rh, rels)
    it = rows(os.path.join(a.src, "CONCEPT_SYNONYM.csv")); sh = next(it); sx = {c: i for i, c in enumerate(sh)}
    write("CONCEPT_SYNONYM.csv", sh, (r for r in it if r[sx["concept_id"]] in keep and r[sx["language_concept_id"]] in LANGS))
    # Tablas pequeñas de referencia: se copian enteras (resuelven los concept_id de tipos de relación
    # y de dominios para FACT_RELATIONSHIP)
    for small in ("RELATIONSHIP.csv", "DOMAIN.csv"):
        if os.path.exists(os.path.join(a.src, small)):
            shutil.copyfile(os.path.join(a.src, small), os.path.join(a.dst, small))
        else:
            print(f"AVISO: falta {small} en {a.src}; FACT_RELATIONSHIP usará los identificadores de respaldo")
    print("listo:", a.dst)


if __name__ == "__main__":
    main()
