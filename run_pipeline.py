#!/usr/bin/env python3
"""Punto de entrada: python3 run_pipeline.py [--config config.json] [--llm]"""
import argparse
import json
import os
import sys

from omop_nlp.offline import enforce_offline


def main():
    ap = argparse.ArgumentParser(description="Notas clínicas -> OMOP CDM v5.4 (local / air-gapped)")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--llm", action="store_true", help="activar extractor LLM local (endpoint en config)")
    ap.add_argument("--cdm-version", help="versión del CDM a escribir (por defecto config.cdm_version o 5.4)")
    ap.add_argument("--from-staging", metavar="DIR",
                    help="no ejecutar el NLP: re-derivar el CDM desde una carpeta de staging existente")
    a = ap.parse_args()
    base = os.path.dirname(os.path.abspath(a.config))
    with open(a.config, encoding="utf-8") as f:
        cfg = json.load(f)
    if cfg.get("offline_strict", True):
        enforce_offline()
        print("Modo air-gap estricto: conexiones no-loopback bloqueadas en el proceso.")

    llm = None
    if (a.llm or cfg["llm"].get("enabled")) and not a.from_staging:
        from omop_nlp.llm import LocalLLM
        c = cfg["llm"]
        llm = LocalLLM(c["base_url"], c["model"], c.get("timeout_s", 120), c.get("allow_non_local", False),
                       c.get("use_proxy", False))
        print(f"LLM local: {c['base_url']} ({c['model']})")

    from omop_nlp.pipeline import run
    report = run(cfg, base, llm, from_staging=a.from_staging, cdm_version=a.cdm_version)
    print(json.dumps({k: report[k] for k in ("mode", "cdm_version", "notes", "table_counts",
                                             "deid_replacements", "unmapped_terms", "truncated_values", "relations") if k in report},
                     ensure_ascii=False, indent=2))
    dq_fail = [d for d in report["data_quality"] if d["status"] != "PASS"]
    print(f"Calidad de datos: {len(report['data_quality']) - len(dq_fail)}/{len(report['data_quality'])} checks PASS")
    for d in dq_fail:
        print("  FAIL:", d["check"], d["failures"])
    if "evaluation" in report:
        for k, v in report["evaluation"].items():
            if isinstance(v, dict):
                print(f"  Evaluación {k:12s} P={v['precision']:.3f} R={v['recall']:.3f} F1={v['f1']:.3f} (tp={v['tp']} fp={v['fp']} fn={v['fn']})")
    if "relation_evaluation" in report:
        for k, v in report["relation_evaluation"].items():
            if isinstance(v, dict):
                print(f"  Relaciones {k:12s} P={v['precision']:.3f} R={v['recall']:.3f} F1={v['f1']:.3f} (tp={v['tp']} fp={v['fp']} fn={v['fn']})")
    print("Salidas en:", os.path.join(base, cfg["paths"]["output_dir"]))
    return 1 if dq_fail else 0


if __name__ == "__main__":
    sys.exit(main())
