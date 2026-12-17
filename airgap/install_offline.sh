#!/usr/bin/env bash
# LADO AIR-GAPPED: verifica integridad, (opcional) instala wheels offline, ejecuta tests y pipeline.
# Uso: bash airgap/install_offline.sh   (desde la raíz del bundle descomprimido)
set -euo pipefail
cd "$(dirname "$0")/.."
echo "== 1. Verificación de integridad"; sha256sum --quiet -c SHA256SUMS && echo "OK"
python3 -c 'import sys; assert sys.version_info >= (3, 10), "Se requiere Python >= 3.10"'
if [[ -d wheelhouse ]]; then
  echo "== 2. Dependencias opcionales (sin índice, sin red)"
  python3 -m pip install --no-index --find-links wheelhouse -r airgap/requirements-optional.txt
fi
echo "== 3. Tests (incluye verificación de bloqueo de red)"; python3 -m unittest discover -s tests
echo "== 4. Ejecución de prueba sobre datos sintéticos"; python3 run_pipeline.py --config config.json
