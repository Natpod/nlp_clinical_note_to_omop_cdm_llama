"""Registro de writers por versión del CDM y materialización (SQLite) validada contra la especificación."""
import os
import sqlite3

from ..cdm_spec import CdmSpec, SpecError
from . import cdm54

WRITERS = {cdm54.CDM_VERSION: cdm54}
# Tablas de extensión (no CDM): estables entre versiones
EXTENSION_DDL = ("CREATE TABLE x_nlp_provenance (cdm_table TEXT NOT NULL, cdm_row_id INTEGER NOT NULL, "
                 "note_nlp_id INTEGER NOT NULL);")
EXTENSION_TABLES = ["x_nlp_provenance"]
VOCAB_TABLES = ["concept"]


def get_writer(version):
    if version not in WRITERS:
        raise SpecError(f"No hay writer para CDM {version}. Disponibles: {sorted(WRITERS)}")
    return WRITERS[version]


def write_cdm(stg, db_path, version, vocab, cfg):
    """Deriva el CDM `version` desde el staging y lo escribe en SQLite. Devuelve (conexión, stats)."""
    writer = get_writer(version)
    spec = CdmSpec(version)
    tables, prov = writer.derive(stg, cfg)
    if os.path.exists(db_path):
        os.remove(db_path)
    con = sqlite3.connect(db_path)
    con.executescript(spec.sqlite_ddl(writer.TABLES + VOCAB_TABLES) + EXTENSION_DDL)
    stats = {"truncated": {}}
    concept_rows = [{k: (c[k] or None) for k in spec.columns("concept")} for c in vocab.concepts.values()]
    for t, rows in [("concept", concept_rows)] + [(t, tables[t]) for t in writer.TABLES]:
        cols = spec.columns(t)
        con.executemany(f"INSERT INTO {t} ({', '.join(f'{chr(34)}{c}{chr(34)}' for c in cols)}) "
                        f"VALUES ({', '.join('?' * len(cols))})",
                        [spec.conform(t, r, stats["truncated"]) for r in rows])
    con.executemany("INSERT INTO x_nlp_provenance VALUES (?,?,?)",
                    [(p["cdm_table"], p["cdm_row_id"], p["note_nlp_id"]) for p in prov])
    con.commit()
    stats["tables"] = writer.TABLES + EXTENSION_TABLES
    return con, spec, stats
