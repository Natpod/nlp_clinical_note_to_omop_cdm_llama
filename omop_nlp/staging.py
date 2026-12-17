"""Capa de STAGING NLP: contrato estable e independiente de la versión del CDM.

El NLP (caro, con datos sensibles) escribe aquí una sola vez. Los writers de cada
versión del CDM leen sólo de aquí: añadir/cambiar una versión del CDM NO requiere
volver a ejecutar el NLP. Cualquier cambio incompatible de este contrato incrementa
STAGING_VERSION (y la versión mayor del ETL).
"""
import csv
import os
import sys

csv.field_size_limit(sys.maxsize)
STAGING_VERSION = "2"
# Versiones de staging que este código sabe leer. v1 = sin stg_relation (se lee como vacía).
COMPATIBLE = {"1": ["stg_relation"], "2": []}

SCHEMAS = {
    "stg_run": [("run_id", "string"), ("staging_version", "string"), ("etl_version", "string"),
                ("nlp_system", "string"), ("nlp_date", "date"), ("vocabulary_sha256", "string"),
                ("notes", "bigint")],
    "stg_note": [("note_source_id", "string"), ("person_source_value", "string"),
                 ("gender_source_value", "string"), ("year_of_birth", "bigint"),
                 ("visit_source_value", "string"), ("note_date", "date"), ("note_title", "string"),
                 ("note_text", "string"), ("run_id", "string")],
    "stg_mention": [("mention_id", "bigint"), ("note_source_id", "string"), ("offset_start", "bigint"),
                    ("offset_end", "bigint"), ("lexical_variant", "string"), ("snippet", "string"),
                    ("source_concept_id", "bigint"), ("concept_id", "bigint"), ("domain_id", "string"),
                    ("assertion", "string"), ("negated", "boolean"), ("subject", "string"),
                    ("certainty", "string"), ("temporal", "string"), ("historical", "boolean"),
                    ("section", "string"), ("method", "string"), ("value_as_number", "double"),
                    ("unit_concept_id", "bigint"), ("unit_source_value", "string"), ("sig", "string"),
                    ("route_concept_id", "bigint"), ("route_source_value", "string"),
                    ("dose_unit_source_value", "string"), ("drug_status", "string"),
                    ("triggers", "string"), ("run_id", "string")],
    # v2: relaciones entre menciones (origen = mention_id_1, destino = mention_id_2)
    "stg_relation": [("relation_id", "bigint"), ("note_source_id", "string"), ("relation_type", "string"),
                     ("mention_id_1", "bigint"), ("mention_id_2", "bigint"), ("trigger", "string"),
                     ("method", "string"), ("run_id", "string")],
}
TABLES = list(SCHEMAS)


def _out(v, typ):
    if v is None:
        return ""
    if typ == "boolean":
        return "true" if v else "false"
    return v


def _in(v, typ):
    if v is None or v == "":
        return None
    if typ == "bigint":
        return int(float(v))
    if typ == "double":
        return float(v)
    if typ == "boolean":
        return str(v).lower() == "true"
    return v


def write(staging_dir, table, rows):
    os.makedirs(staging_dir, exist_ok=True)
    cols = SCHEMAS[table]
    with open(os.path.join(staging_dir, f"{table}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([c for c, _ in cols])
        for r in rows:
            w.writerow([_out(r.get(c), t) for c, t in cols])


def read(staging_dir, table):
    path = os.path.join(staging_dir, f"{table}.csv")
    if not os.path.exists(path):
        raise FileNotFoundError(f"Falta {path}: ¿es una carpeta de staging válida?")
    types = dict(SCHEMAS[table])
    with open(path, encoding="utf-8", newline="") as f:
        return [{c: _in(v, types.get(c, "string")) for c, v in r.items()} for r in csv.DictReader(f)]


def read_all(staging_dir):
    runs = read(staging_dir, "stg_run")
    if len(runs) != 1:
        raise ValueError(f"stg_run debe tener exactamente 1 fila (tiene {len(runs)})")
    ver = runs[0]["staging_version"]
    if ver not in COMPATIBLE:
        raise ValueError(f"Staging v{ver} incompatible con este código (lee v{', v'.join(sorted(COMPATIBLE))})")
    data = {"stg_run": runs}
    for t in TABLES[1:]:
        data[t] = [] if t in COMPATIBLE[ver] else read(staging_dir, t)
    return data
