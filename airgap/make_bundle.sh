#!/usr/bin/env bash
# LADO CONECTADO: construye el bundle que se transfiere al entorno air-gapped.
# Uso: airgap/make_bundle.sh [ATHENA_DIR] [MODELO_GGUF]
#   ATHENA_DIR  : carpeta con la descarga de Athena (CONCEPT.csv, CONCEPT_SYNONYM.csv, CONCEPT_RELATIONSHIP.csv...)
#                 si se omite, se usa el vocabulario demo de ./vocab
#   MODELO_GGUF : (opcional) fichero de modelo para el extractor LLM local (llama.cpp)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(python3 -c 'import sys; sys.path.insert(0, "'"$ROOT"'"); import omop_nlp; print(omop_nlp.__version__)')"
OUT="$ROOT/dist/omop-nlp-airgap-$VERSION"
rm -rf "$OUT" && mkdir -p "$OUT"

# 0. Recursos externos vía mirror interno / proxy (HTTP_PROXY, http_proxy, NO_PROXY, no_proxy,
#    OMOP_MIRRORS...). Si no hay acceso se usan las copias locales actuales, verificadas por sha256.
#    Ver docs/RED_PROXY_MIRROR.md
python3 "$ROOT/tools/fetch_assets.py" --report "$OUT/ASSETS_PROVENANCE.json"

cp -r "$ROOT/omop_nlp" "$ROOT/tests" "$ROOT/tools" "$ROOT/airgap" "$ROOT/cloudera" "$ROOT/cdm_spec" "$OUT/"
cp "$ROOT/run_pipeline.py" "$ROOT/config.json" "$ROOT/README.md" "$OUT/" && cp -r "$ROOT/docs" "$OUT/"
mkdir -p "$OUT/data" && cp "$ROOT"/data/*.csv "$OUT/data/"   # datos sintéticos de prueba
find "$OUT" -name __pycache__ -type d -prune -exec rm -rf {} +

VOCAB_SRC="${1:-$ROOT/vocab}"
mkdir -p "$OUT/vocab"
for f in CONCEPT.csv CONCEPT_SYNONYM.csv CONCEPT_RELATIONSHIP.csv; do cp "$VOCAB_SRC/$f" "$OUT/vocab/"; done
# Opcionales (Athena las trae): tipos de relación y dominios para FACT_RELATIONSHIP
for f in RELATIONSHIP.csv DOMAIN.csv PROVENANCE.md; do
  if [[ -f "$VOCAB_SRC/$f" ]]; then cp "$VOCAB_SRC/$f" "$OUT/vocab/"; fi
done

if [[ -n "${2:-}" ]]; then mkdir -p "$OUT/models" && cp "$2" "$OUT/models/"; fi

# El núcleo NO tiene dependencias de terceros (sólo stdlib de Python >= 3.10).
# Si se añaden (p.ej. duckdb, psycopg), descargar las wheels para la plataforma destino:
if [[ -s "$ROOT/airgap/requirements-optional.txt" ]] && grep -qv '^\s*#' "$ROOT/airgap/requirements-optional.txt"; then
  # Proxy normalizado (HTTPS derivado de HTTP_PROXY si hace falta) y CA corporativa.
  # Para un mirror de PyPI (Nexus/Artifactory/devpi) exporte PIP_INDEX_URL antes de ejecutar.
  eval "$(python3 "$ROOT/tools/fetch_assets.py" --print-env)"
  python3 -m pip download -r "$ROOT/airgap/requirements-optional.txt" -d "$OUT/wheelhouse" \
    --only-binary=:all: --platform manylinux2014_x86_64 --python-version 3.12
fi

(cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
tar -C "$ROOT/dist" -czf "$OUT.tar.gz" "$(basename "$OUT")"
sha256sum "$OUT.tar.gz" > "$OUT.tar.gz.sha256"
echo "Bundle: $OUT.tar.gz"
echo "Hash  : $(cut -d' ' -f1 "$OUT.tar.gz.sha256")  (anótelo en el registro de transferencia)"
