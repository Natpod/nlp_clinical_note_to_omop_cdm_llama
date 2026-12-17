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
# Tablas de vocabulario opcionales: se cargan si el vocabulario las trae (Athena siempre las trae)
OPTIONAL_VOCAB = {"relationship": "relationships", "domain": "domains"}


def get_writer(version):
    if version not in WRITERS:
        raise SpecError(f"No hay writer para CDM {version}. Disponibles: {sorted(WRITERS)}")
    return WRITERS[version]


def write_cdm(stg, db_path, version, vocab, cfg):
    """Deriva el CDM `version` desde el staging y lo escribe en SQLite. Devuelve (conexión, stats)."""
    writer = get_writer(version)
    spec = CdmSpec(version)
    stats = {"truncated": {}}
    tables, prov = writer.derive(stg, cfg, vocab, stats)
    if os.path.exists(db_path):
        os.remove(db_path)
    con = sqlite3.connect(db_path)
    vocab_rows = {"concept": [{k: (c[k] or None) for k in spec.columns("concept")} for c in vocab.concepts.values()]}
    for t, attr in OPTIONAL_VOCAB.items():
        if getattr(vocab, attr, None):
            vocab_rows[t] = [{k: v[k] for k in spec.columns(t)} for v in getattr(vocab, attr).values()]
    con.executescript(spec.sqlite_ddl(writer.TABLES + list(vocab_rows)) + EXTENSION_DDL)
    for t, rows in list(vocab_rows.items()) + [(t, tables[t]) for t in writer.TABLES]:
        cols = spec.columns(t)
        con.executemany(f"INSERT INTO {t} ({', '.join(f'{chr(34)}{c}{chr(34)}' for c in cols)}) "
                        f"VALUES ({', '.join('?' * len(cols))})",
                        [spec.conform(t, r, stats["truncated"]) for r in rows])
    con.executemany("INSERT INTO x_nlp_provenance VALUES (?,?,?)",
                    [(p["cdm_table"], p["cdm_row_id"], p["note_nlp_id"]) for p in prov])
    con.commit()
    stats["tables"] = writer.TABLES + EXTENSION_TABLES
    stats["vocab_tables"] = list(vocab_rows)
    return con, spec, stats
