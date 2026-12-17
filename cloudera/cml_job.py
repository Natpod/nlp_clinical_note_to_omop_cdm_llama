#!/usr/bin/env python3
"""Job de Cloudera Machine Learning (CML / Cloudera AI) o de edge node CDP.

Bases de datos (con --target-db omop_cdm y --cdm-version 5.4):
  omop_cdm_staging   staging NLP (independiente de la versión del CDM)
  omop_cdm_v54_a/_b  tablas CDM físicas de la versión 5.4, dos huecos blue/green: cada carga
                     escribe en el hueco NO publicado, así nunca toca lo que ven los consumidores
  omop_vocab_<ver>   vocabulario Athena (--vocab-db), independiente de la versión del CDM
  omop_cdm           SÓLO VISTAS -> hueco publicado + vocabulario (propiedades omop.points_to /
                     omop.vocab_points_to)

Modos:
  completo      : notas (--notes CSV | --source-table Hive) -> NLP -> staging + CDM
  re-derivación : --from-staging-db omop_cdm_staging -> CDM de --cdm-version, SIN NLP

Ejemplos (Script del Job en CML: cloudera/cml_job.py, con estos "Arguments"):
  --notes data/notes.csv                                                       # demo local, sin Spark
  --source-table his.notas_clinicas --mapping '{...}' --target-db omop_cdm --publish
  --from-staging-db omop_cdm_staging --cdm-version 5.4 --target-db omop_cdm     # nueva versión, sin publicar
  --point-to omop_cdm_v54_a --target-db omop_cdm                                 # publicar/volver atrás a mano
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "cloudera"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(ROOT, "cloudera", "config.cloudera.json"))
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--notes", help="CSV de notas ya preparado")
    src.add_argument("--source-table", help="tabla Hive/Impala (o SELECT ...) con las notas")
    src.add_argument("--from-staging-db", help="re-derivar el CDM desde el staging guardado en Hive (sin NLP)")
    src.add_argument("--point-to", metavar="BASE_FISICA",
                     help="sólo apuntar las vistas de --target-db a una base física existente (vuelta atrás)")
    ap.add_argument("--mapping", default="{}", help='JSON {columna_pipeline: expr_origen}')
    ap.add_argument("--where")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--cdm-version", help="por defecto: cdm_version de la config")
    ap.add_argument("--target-db", help="nombre LÓGICO del CDM (p.ej. omop_cdm); la base física será <nombre>_v54")
    ap.add_argument("--staging-db", help="base del staging (por defecto <target-db>_staging)")
    ap.add_argument("--publish", action="store_true",
                    help="apuntar las vistas de <target-db> a la base física (sólo si todos los checks pasan)")
    ap.add_argument("--vocab-db", help="base del vocabulario (p.ej. omop_vocab_20261201); las vistas de "
                                         "vocabulario apuntan aquí. Si se omite al publicar, se mantiene la publicada")
    ap.add_argument("--load-vocab", nargs="?", const="vocab",
                    help="cargar CONCEPT/CONCEPT_RELATIONSHIP/CONCEPT_SYNONYM en --vocab-db (ruta local o hdfs://)")
    ap.add_argument("--format", default="parquet", choices=["parquet", "iceberg", "orc"])
    ap.add_argument("--db-location", help="ruta base HDFS/Ozone/S3 para las bases que se creen")
    ap.add_argument("--keep-output", default=os.path.join(ROOT, "output"),
                    help="carpeta del proyecto donde dejar informe/CSV (vacío = no copiar)")
    ap.add_argument("--llm", action="store_true")
    a = ap.parse_args()

    with open(a.config, encoding="utf-8") as f:
        cfg = json.load(f)
    version = a.cdm_version or cfg.get("cdm_version", "5.4")
    from omop_nlp.cdm_spec import version_tag
    from omop_nlp.writers import get_writer
    get_writer(version)                       # falla pronto si la versión no está soportada
    if (a.publish or a.point_to) and not a.target_db:
        sys.exit("--publish/--point-to requieren --target-db")
    if a.load_vocab and not a.vocab_db:
        sys.exit("--load-vocab requiere --vocab-db (el vocabulario va en su propia base)")
    if a.point_to:
        from spark_io import get_spark, published_db, publish_views
        sp = get_spark()
        try:
            before = published_db(sp, a.target_db)
            publish_views(sp, a.target_db, a.point_to, a.vocab_db)
            print(f"Vistas {a.target_db}.*: {before} -> {a.point_to}")
        finally:
            sp.stop()
        return 0
    if (a.notes or a.source_table) and not os.environ.get("OMOP_NLP_SALT"):
        sys.exit("Falta OMOP_NLP_SALT (Project Settings > Advanced > Environment Variables).")

    work = tempfile.mkdtemp(prefix="omop_nlp_")   # disco LOCAL del pod (no NFS)
    spark = None
    try:
        def get_spark_once():
            nonlocal spark
            if spark is None:
                from spark_io import get_spark
                spark = get_spark()
            return spark

        if a.publish:                         # comprobar antes de hacer trabajo
            from spark_io import check_logical_db
            check_logical_db(get_spark_once(), a.target_db)
        cmd_extra = ["--cdm-version", version]
        notes = os.path.abspath(a.notes) if a.notes else os.path.join(work, "notes.csv")
        if a.source_table:
            from spark_io import export_notes
            n = export_notes(get_spark_once(), a.source_table, notes, json.loads(a.mapping), a.where, a.limit)
            print(f"[1] {n} notas extraídas de {a.source_table}")
        elif a.from_staging_db:
            from spark_io import export_staging
            sdir = os.path.join(work, "staging_in")
            print(f"[1] Staging leído de {a.from_staging_db}: {export_staging(get_spark_once(), a.from_staging_db, sdir)}")
            cmd_extra += ["--from-staging", sdir]

        cfg["paths"]["notes"] = notes
        cfg["paths"]["output_dir"] = os.path.join(work, "output")
        cfg["paths"]["vocab_dir"] = os.path.join(ROOT, cfg["paths"]["vocab_dir"])
        if cfg["paths"].get("gold"):
            cfg["paths"]["gold"] = os.path.join(ROOT, cfg["paths"]["gold"])
        run_cfg = os.path.join(work, "config.json")
        with open(run_cfg, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        cmd = [sys.executable, os.path.join(ROOT, "run_pipeline.py"), "--config", run_cfg] + cmd_extra
        if a.llm and not a.from_staging_db:
            cmd.append("--llm")
        print("[2] NLP/CDM:", " ".join(cmd))
        rc = subprocess.call(cmd, cwd=ROOT)      # guarda air-gap activa dentro del subproceso
        if rc not in (0, 1):
            sys.exit(f"El pipeline falló (código {rc})")
        dq_ok = rc == 0

        out = cfg["paths"]["output_dir"]
        if a.target_db:
            from spark_io import load_cdm, load_staging, load_vocabulary, physical_db, publish_views, published_db
            sp = get_spark_once()
            phys = physical_db(sp, a.target_db, version)
            counts = load_cdm(sp, os.path.join(out, "cdm_" + version_tag(version), "csv"), phys, version,
                              a.format, a.db_location)
            print(f"[3] CDM {version} cargado en {phys}: {counts}")
            if not a.from_staging_db:
                sdb = a.staging_db or f"{a.target_db}_staging"
                print(f"[3] Staging cargado en {sdb}: {load_staging(sp, os.path.join(out, 'staging'), sdb, a.format, a.db_location)}")
            if a.load_vocab:
                vdir = a.load_vocab if "://" in a.load_vocab else os.path.join(ROOT, a.load_vocab)
                print(f"[3] Vocabulario cargado en {a.vocab_db}: "
                      f"{load_vocabulary(sp, vdir, a.vocab_db, version, a.format, a.db_location)}")
            if a.publish:
                if not dq_ok:
                    print(f"[4] NO se publica: hay checks de calidad en FAIL. {a.target_db} sigue apuntando a "
                          f"{published_db(sp, a.target_db)}; lo cargado queda en {phys} para revisión.")
                else:
                    _, impala_sql = publish_views(sp, a.target_db, phys, a.vocab_db)
                    with open(os.path.join(out, "publish_views_impala.sql"), "w", encoding="utf-8") as f:
                        f.write("\n".join(impala_sql) + "\n")
                    print(f"[4] Publicado: vistas {a.target_db}.* -> {phys} "
                          f"(SQL equivalente para Impala en publish_views_impala.sql)")
        if a.keep_output:
            shutil.rmtree(a.keep_output, ignore_errors=True)
            shutil.copytree(out, a.keep_output)
            print(f"[5] Salidas copiadas a {a.keep_output}")
        return rc
    finally:
        if spark is not None:
            spark.stop()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
