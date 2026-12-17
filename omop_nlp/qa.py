"""Controles de calidad y evaluación.

Los checks estructurales (obligatoriedad, claves foráneas, dominio de cada *_concept_id) se
GENERAN desde la especificación oficial de la versión del CDM; los de contenido (plausibilidad,
PHI residual, trazabilidad) son propios del pipeline.
"""
import csv
import os

PLAUSIBLE = {3004410: (3, 20), 3004249: (50, 260), 3012888: (30, 160), 3027018: (20, 250), 3025315: (1, 350),
             3020891: (30, 45), 3016723: (0.1, 20), 3000963: (3, 25), 40762499: (50, 100), 3028437: (10, 400)}
# (tabla, concepto principal, dominio esperado, columna de fecha)
CLINICAL = [("condition_occurrence", "condition_concept_id", "Condition", "condition_start_date"),
            ("drug_exposure", "drug_concept_id", "Drug", "drug_exposure_start_date"),
            ("measurement", "measurement_concept_id", "Measurement", "measurement_date"),
            ("observation", "observation_concept_id", "Observation", "observation_date")]


def spec_checks(spec, tables):
    """[(nombre, sql)] derivados de la especificación para las tablas escritas."""
    written = set(tables)
    out = []
    for t in tables:
        if t not in spec.tables:
            continue
        for f in spec.fields(t):
            c = f'"{f.name}"'
            if f.required:
                out.append((f"[spec] {t}.{f.name} obligatoria no nula", f"SELECT COUNT(*) FROM {t} WHERE {c} IS NULL"))
            if f.fk_table == "concept" and f.fk_domain:
                out.append((f"[spec] {t}.{f.name} ∈ dominio {f.fk_domain} (o 0)",
                            f"SELECT COUNT(*) FROM {t} WHERE {c} IS NOT NULL AND {c}<>0 AND {c} NOT IN "
                            f"(SELECT concept_id FROM concept WHERE domain_id='{f.fk_domain}')"))
            elif f.fk_table in written and f.fk_field and f.fk_table != t:
                out.append((f"[spec] {t}.{f.name} → {f.fk_table}.{f.fk_field}",
                            f"SELECT COUNT(*) FROM {t} WHERE {c} IS NOT NULL AND {c} NOT IN "
                            f"(SELECT {f.fk_field} FROM {f.fk_table})"))
    return out


def data_quality(con, spec, tables):
    checks = spec_checks(spec, tables)
    for t, col, dom, dcol in CLINICAL:
        checks.append((f"{t}: concepto principal estándar",
                       f"SELECT COUNT(*) FROM {t} x LEFT JOIN concept c ON c.concept_id=x.{col} "
                       f"WHERE c.concept_id IS NULL OR c.standard_concept IS NOT 'S'"))
        checks.append((f"{t}: fecha dentro de observation_period",
                       f"SELECT COUNT(*) FROM {t} x WHERE NOT EXISTS (SELECT 1 FROM observation_period o "
                       f"WHERE o.person_id=x.person_id AND x.{dcol} BETWEEN o.observation_period_start_date "
                       f"AND o.observation_period_end_date)"))
    cases = " OR ".join(f"(measurement_concept_id={c} AND (value_as_number<{lo} OR value_as_number>{hi}))"
                        for c, (lo, hi) in PLAUSIBLE.items())
    checks += [
        ("measurement: unidad informada", "SELECT COUNT(*) FROM measurement WHERE unit_concept_id IS NULL OR unit_concept_id=0"),
        ("measurement: valor plausible", f"SELECT COUNT(*) FROM measurement WHERE {cases}"),
        ("note: sin identificadores residuales (DNI/teléfono/email)",
         "SELECT COUNT(*) FROM note WHERE note_text GLOB '*[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][A-Z]*' "
         "OR note_text GLOB '*[6789][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]*' OR note_text LIKE '%@%.%'"),
        ("trazabilidad: todo registro clínico NLP tiene procedencia",
         "SELECT " + " + ".join(f"(SELECT COUNT(*) FROM {t} x WHERE NOT EXISTS (SELECT 1 FROM x_nlp_provenance p "
                                f"WHERE p.cdm_table='{t}' AND p.cdm_row_id=x.{t}_id))" for t, *_ in CLINICAL)),
    ]
    if "fact_relationship" in tables:
        checks += relationship_checks(con)
    res = []
    for name, sql in checks:
        n = con.execute(sql).fetchone()[0]
        res.append({"check": name, "failures": n, "status": "PASS" if n == 0 else "FAIL"})
    return res


# domain_concept_id -> tabla de hechos (ids de dominio OMOP; ver writers/cdm54.py)
FACT_TABLES = {19: "condition_occurrence", 13: "drug_exposure", 21: "measurement", 27: "observation"}


def relationship_checks(con):
    has_rel = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='relationship'").fetchone()[0]
    fr = "fact_relationship"
    exists = " OR ".join(f"(x.domain_concept_id_{{i}}={d} AND x.fact_id_{{i}} IN (SELECT {t}_id FROM {t}))"
                         for d, t in FACT_TABLES.items())
    out = [(f"fact_relationship: fact_id_{i} existe en la tabla de su domain_concept_id_{i}",
            f"SELECT COUNT(*) FROM {fr} x WHERE NOT ({exists.format(i=i)})") for i in (1, 2)]
    out.append(("fact_relationship: sin hechos relacionados consigo mismos",
                f"SELECT COUNT(*) FROM {fr} WHERE domain_concept_id_1=domain_concept_id_2 AND fact_id_1=fact_id_2"))
    out.append(("fact_relationship: sin filas duplicadas",
                f"SELECT COUNT(*) - COUNT(DISTINCT domain_concept_id_1||'|'||fact_id_1||'|'||domain_concept_id_2||'|'"
                f"||fact_id_2||'|'||relationship_concept_id) FROM {fr}"))
    out.append(("fact_relationship: los hechos relacionados son de la misma persona",
                f"SELECT COUNT(*) FROM {fr} x WHERE " + " OR ".join(
                    f"(x.domain_concept_id_1={d1} AND x.domain_concept_id_2={d2} AND (SELECT person_id FROM {t1} "
                    f"WHERE {t1}_id=x.fact_id_1) IS NOT (SELECT person_id FROM {t2} WHERE {t2}_id=x.fact_id_2))"
                    for d1, t1 in FACT_TABLES.items() for d2, t2 in FACT_TABLES.items())))
    if has_rel:
        out.append(("fact_relationship: relationship_concept_id ∈ RELATIONSHIP",
                    f"SELECT COUNT(*) FROM {fr} WHERE relationship_concept_id NOT IN "
                    f"(SELECT relationship_concept_id FROM relationship)"))
        out.append(("fact_relationship: cada fila tiene su relación inversa",
                    f"SELECT COUNT(*) FROM {fr} x JOIN relationship r ON r.relationship_concept_id=x.relationship_concept_id "
                    f"JOIN relationship rr ON rr.relationship_id=r.reverse_relationship_id WHERE NOT EXISTS ("
                    f"SELECT 1 FROM {fr} y WHERE y.domain_concept_id_1=x.domain_concept_id_2 AND y.fact_id_1=x.fact_id_2 "
                    f"AND y.domain_concept_id_2=x.domain_concept_id_1 AND y.fact_id_2=x.fact_id_1 "
                    f"AND y.relationship_concept_id=rr.relationship_concept_id)"))
    return out


def evaluate_relations(mentions, relations, gold_path):
    """Relaciones a nivel de nota y concepto: (nota, tipo, concept_id origen, concept_id destino)."""
    by_id = {m["mention_id"]: m for m in mentions}
    sys_set = {(str(r["note_source_id"]), r["relation_type"], int(by_id[r["mention_id_1"]]["concept_id"]),
                int(by_id[r["mention_id_2"]]["concept_id"])) for r in relations}
    with open(gold_path, encoding="utf-8", newline="") as f:
        gold = {(r["note_source_id"], r["relation_type"], int(r["concept_id_1"]), int(r["concept_id_2"]))
                for r in csv.DictReader(f)}
    out = {"overall": _prf(sys_set, gold)}
    for t in sorted({k[1] for k in gold | sys_set}):
        out[t] = _prf({k for k in sys_set if k[1] == t}, {k for k in gold if k[1] == t})
    out["false_positives"] = sorted(map(list, sys_set - gold))
    out["false_negatives"] = sorted(map(list, gold - sys_set))
    return out


def _prf(s, g):
    tp = len(s & g)
    p = tp / len(s) if s else 0.0
    r = tp / len(g) if g else 0.0
    return {"tp": tp, "fp": len(s - g), "fn": len(g - s), "precision": round(p, 3), "recall": round(r, 3),
            "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0}


def _key(note, domain, cid, assertion, value):
    return (str(note), domain, int(cid), assertion, value)


def evaluate(mentions, gold_path):
    """mentions: filas de stg_mention."""
    sys_set = set()
    for m in mentions:
        if not m["concept_id"]:
            continue
        if m["domain_id"] == "Measurement":
            if m["value_as_number"] is None:
                continue
            sys_set.add(_key(m["note_source_id"], "Measurement", m["concept_id"], "present", f"{m['value_as_number']:g}"))
        else:
            sys_set.add(_key(m["note_source_id"], m["domain_id"], m["concept_id"], m["assertion"], ""))
    with open(gold_path, encoding="utf-8", newline="") as f:
        gold = {_key(r["note_source_id"], r["domain"], r["concept_id"], r["assertion"], r["value"]) for r in csv.DictReader(f)}
    prf = _prf
    out = {"overall": prf(sys_set, gold)}
    for d in sorted({k[1] for k in gold}):
        out[d] = prf({k for k in sys_set if k[1] == d}, {k for k in gold if k[1] == d})
    out["false_positives"] = sorted(map(list, sys_set - gold))
    out["false_negatives"] = sorted(map(list, gold - sys_set))
    return out


def export_csv(con, out_dir, skip=("concept", "relationship", "domain")):
    """Exporta las tablas del CDM y de extensión (no las de vocabulario, que ya son ficheros)."""
    os.makedirs(out_dir, exist_ok=True)
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if t in skip:
            continue
        cur = con.execute(f"SELECT * FROM {t}")
        with open(os.path.join(out_dir, f"{t}.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([d[0] for d in cur.description])
            w.writerows(cur)
