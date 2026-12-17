#!/usr/bin/env bash
# LADO CONECTADO: descarga la especificación oficial de una versión del OMOP CDM
# (repositorio OHDSI/CommonDataModel, licencia Apache-2.0) para incluirla en el bundle.
# Uso: tools/fetch_cdm_spec.sh 5.4 [ref_git]      (ref por defecto: commit actual de main)
set -euo pipefail
VER="${1:?versión, p.ej. 5.4}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="https://github.com/OHDSI/CommonDataModel"
REF="${2:-$(git ls-remote "$REPO" refs/heads/main | cut -f1)}"
DST="$ROOT/cdm_spec/v$VER"
mkdir -p "$DST"
for f in "OMOP_CDMv${VER}_Field_Level.csv" "OMOP_CDMv${VER}_Table_Level.csv"; do
  curl -sSfL -o "$DST/$f" "https://raw.githubusercontent.com/OHDSI/CommonDataModel/$REF/inst/csv/$f"
done
{
  echo "Fuente : $REPO (inst/csv), licencia Apache-2.0"
  echo "Ref    : $REF"
  echo "Fecha  : $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  (cd "$DST" && sha256sum OMOP_CDM*.csv)
} > "$DST/SOURCE.txt"
cat "$DST/SOURCE.txt"
