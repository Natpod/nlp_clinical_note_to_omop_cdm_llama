"""E/S con Hive/Impala vía Spark para el job de Cloudera.

- Esquemas de las tablas CDM y de vocabulario: desde la ESPECIFICACIÓN oficial de la versión.
- Esquemas de staging: desde el contrato de omop_nlp/staging.py.
- Bases físicas por versión y hueco blue/green (omop_cdm_v54_a / _b) + base lógica de vistas (omop_cdm).

Se ejecuta SIN la guarda air-gap del proceso (Spark/Metastore hablan con nodos del
clúster), pero dentro de la red del clúster. Requiere Spark Runtime Addon en CML
o spark3-submit en un edge node.
"""
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omop_nlp import staging  # noqa: E402
from omop_nlp.cdm_spec import CdmSpec, version_tag  # noqa: E402
from omop_nlp.writers import EXTENSION_TABLES, get_writer  # noqa: E402

NOTE_COLS = ["note_source_id", "person_source_value", "gender", "year_of_birth",
             "visit_type", "note_date", "note_title", "note_text"]
EXTENSION_SCHEMAS = {"x_nlp_provenance": [("cdm_table", "string"), ("cdm_row_id", "int"), ("note_nlp_id", "int")]}
VOCAB_TABLES = ["concept", "concept_relationship", "concept_synonym", "relationship", "domain"]
# Opcionales en la carpeta de vocabulario (Athena siempre las trae; vocabularios antiguos de este proyecto no)
OPTIONAL_VOCAB_TABLES = {"relationship", "domain"}


def get_spark(app="omop-nlp"):
    from pyspark.sql import SparkSession
    return SparkSession.builder.appName(app).enableHiveSupport().getOrCreate()


SLOTS = ("a", "b")


def _db_property(spark, db, key):
    import re
    if not spark.catalog.databaseExists(db):
        return None
    for r in spark.sql(f"DESCRIBE DATABASE EXTENDED {db}").collect():
        m = re.search(re.escape(key) + r",([\w]+)", str(r[1])) if r[0] == "Properties" else None
        if m:
            return m.group(1)
    return None


def published_db(spark, logical):
    """Base física CDM a la que apuntan hoy las vistas de `logical` (o None)."""
    return _db_property(spark, logical, "omop.points_to")


def published_vocab_db(spark, logical):
    return _db_property(spark, logical, "omop.vocab_points_to")


def physical_db(spark, logical, version):
    """Hueco blue/green de la versión que NO está publicado: <logical>_v54_a | <logical>_v54_b.
    Así una recarga (aunque sea de la misma versión) nunca toca lo que ven los consumidores."""
    current = published_db(spark, logical)
    for slot in SLOTS:
        db = f"{logical}_{version_tag(version)}_{slot}"
        if db != current:
            return db


def check_logical_db(spark, logical):
    """La base lógica sólo puede contener vistas (falla ANTES de hacer trabajo)."""
    if spark.catalog.databaseExists(logical):
        real = sorted(t.name for t in spark.catalog.listTables(logical) if not t.isTemporary and t.tableType != "VIEW")
        if real:
            raise RuntimeError(f"{logical} contiene tablas reales {real}: debe contener sólo vistas. "
                               f"Renómbrela o muévala antes de publicar.")


def cdm_schemas(version):
    spec = CdmSpec(version)
    out = {t: [(f.name, f.spark_type) for f in spec.fields(t)] for t in get_writer(version).TABLES + VOCAB_TABLES}
    out.update(EXTENSION_SCHEMAS)
    return out


def _uri(path):
    return path if "://" in path else "file://" + os.path.abspath(path)


def _create_db(spark, db, location=None):
    loc = f" LOCATION '{location.rstrip('/')}/{db}.db'" if location else ""
    spark.sql(f"CREATE DATABASE IF NOT EXISTS {db}{loc}")


def load_csv_table(spark, path, db, table, schema, fmt="parquet", sep=",", date_fmt=None):
    from pyspark.sql import functions as F
    reader = spark.read.option("header", True).option("sep", sep)
    if sep == "\t":                                   # TSV de Athena: sin comillas
        reader = reader.option("quote", "\u0000")
    else:
        reader = reader.option("multiLine", True).option("escape", '"').option("quote", '"')
    df = reader.csv(_uri(path))
    sel = []
    for c, typ in schema:
        col = F.col(f"`{c}`")
        col = F.to_date(col, date_fmt) if (typ == "date" and date_fmt) else col.cast(typ)
        sel.append(col.alias(c))
    df.select(sel).write.mode("overwrite").format(fmt).saveAsTable(f"{db}.{table}")
    return spark.table(f"{db}.{table}").count()


def load_cdm(spark, csv_dir, db, version, fmt="parquet", location=None):
    """Carga las tablas CDM (validadas ya contra la spec) en la base FÍSICA de la versión."""
    _create_db(spark, db, location)
    counts = {}
    for t, schema in cdm_schemas(version).items():
        path = os.path.join(csv_dir, f"{t}.csv")
        if t not in VOCAB_TABLES and os.path.exists(path):
            counts[t] = load_csv_table(spark, path, db, t, schema, fmt)
    return counts


def load_vocabulary(spark, vocab_dir, db, version, fmt="parquet", location=None):
    """TSV de Athena -> tablas de vocabulario en su PROPIA base (p.ej. omop_vocab_20261201)."""
    _create_db(spark, db, location)
    schemas = cdm_schemas(version)
    out = {}
    for t in VOCAB_TABLES:
        path = os.path.join(vocab_dir, t.upper() + ".csv")
        if t in OPTIONAL_VOCAB_TABLES and not os.path.exists(path):
            continue
        out[t] = load_csv_table(spark, path, db, t, schemas[t], fmt, sep="\t", date_fmt="yyyyMMdd")
    return out


def load_staging(spark, staging_dir, db, fmt="parquet", location=None):
    _create_db(spark, db, location)
    out = {}
    for t, cols in staging.SCHEMAS.items():
        path = os.path.join(staging_dir, f"{t}.csv")
        if t == "stg_relation" and not os.path.exists(path):      # staging v1 (sin relaciones)
            continue
        out[t] = load_csv_table(spark, path, db, t, cols, fmt)
    return out


def _export(spark, query, cols, out_csv):
    n = 0
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for row in spark.sql(query).toLocalIterator():      # en streaming hacia el driver
            w.writerow(["" if v is None else v for v in row])
            n += 1
    return n


def export_notes(spark, source, out_csv, mapping=None, where=None, limit=None):
    """Tabla (o SELECT) de notas del HIS -> CSV de entrada del pipeline.
    mapping: {columna_pipeline: expresión SQL sobre el origen}."""
    mapping = mapping or {}
    sel = ", ".join(f"CAST({mapping.get(c, c)} AS STRING) AS {c}" for c in NOTE_COLS)
    src = f"({source}) t" if source.strip().lower().startswith("select") else source
    q = f"SELECT {sel} FROM {src}" + (f" WHERE {where}" if where else "") + (f" LIMIT {int(limit)}" if limit else "")
    return _export(spark, q, NOTE_COLS, out_csv)


def export_staging(spark, db, out_dir):
    """Staging guardado en Hive -> carpeta local (para re-derivar sin NLP)."""
    os.makedirs(out_dir, exist_ok=True)
    out = {}
    for t, cols in staging.SCHEMAS.items():
        names = [c for c, _ in cols]
        if t == "stg_relation" and t not in {x.name for x in spark.catalog.listTables(db)}:   # staging v1
            continue
        out[t] = _export(spark, f"SELECT {', '.join(names)} FROM {db}.{t}", names, os.path.join(out_dir, f"{t}.csv"))
    return out


def publish_views(spark, logical_db, physical, vocab_db=None):
    """Apunta la base lógica (sólo vistas) a la base física CDM y a la de vocabulario.
    Si no se indica vocab_db se mantiene la publicada. Devuelve (sql_spark, sql_impala).
    Se niega si la base lógica contiene TABLAS reales (para no pisar datos)."""
    check_logical_db(spark, logical_db)
    vocab_db = vocab_db or published_vocab_db(spark, logical_db)
    for db in filter(None, (physical, vocab_db)):
        if not spark.catalog.databaseExists(db):
            raise RuntimeError(f"La base {db} no existe")
    _create_db(spark, logical_db)
    source = {t.name: physical for t in spark.catalog.listTables(physical)
              if not t.isTemporary and t.name not in VOCAB_TABLES}
    if vocab_db:
        source.update({t.name: vocab_db for t in spark.catalog.listTables(vocab_db)
                       if not t.isTemporary and t.name in VOCAB_TABLES})
    target = set(source)
    current = {t.name for t in spark.catalog.listTables(logical_db) if not t.isTemporary}
    spark_sql, impala_sql = [], [f"CREATE DATABASE IF NOT EXISTS {logical_db};"]
    for t in sorted(target):
        spark_sql.append(f"CREATE OR REPLACE VIEW {logical_db}.{t} AS SELECT * FROM {source[t]}.{t}")
        impala_sql += [f"DROP VIEW IF EXISTS {logical_db}.{t};",
                       f"CREATE VIEW {logical_db}.{t} AS SELECT * FROM {source[t]}.{t};"]
    for t in sorted(set(current) - target):          # tablas que ya no existen en la versión nueva
        spark_sql.append(f"DROP VIEW IF EXISTS {logical_db}.{t}")
        impala_sql.append(f"DROP VIEW IF EXISTS {logical_db}.{t};")
    props = f"'omop.points_to'='{physical}'" + (f", 'omop.vocab_points_to'='{vocab_db}'" if vocab_db else "")
    spark_sql.append(f"ALTER DATABASE {logical_db} SET DBPROPERTIES ({props})")
    impala_sql.append(f"ALTER DATABASE {logical_db} SET DBPROPERTIES ({props});")
    for q in spark_sql:
        spark.sql(q)
    return spark_sql, impala_sql
