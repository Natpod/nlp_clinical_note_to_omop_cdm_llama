#!/usr/bin/env bash
# LADO CONECTADO: descarga la especificación oficial de una versión del OMOP CDM
# (OHDSI/CommonDataModel, Apache-2.0) vía mirror interno / proxy (ver docs/RED_PROXY_MIRROR.md).
# Si no hay acceso, se conserva la copia local existente.
# Uso: tools/fetch_cdm_spec.sh 5.4 [ref_git]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$ROOT/tools/fetch_assets.py" --cdm-spec "${1:?versión, p.ej. 5.4}" ${2:+--ref "$2"}
