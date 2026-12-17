"""Orquestación end-to-end.

  extract():  notas -> desidentificación -> NLP -> STAGING (independiente de la versión del CDM)
  run():      [extract()] -> writer CDM <versión> (validado contra la especificación) -> QA -> informe

Con `from_staging` se vuelve a derivar el CDM sin ejecutar el NLP (cambio de versión del CDM,
cambio de reglas de derivación...).
"""
import csv
import datetime as dt
import json
import os
import time
import uuid
from collections import Counter

from . import __version__, staging
from .cdm_spec import version_tag
from .deid import deidentify, pseudonym
from .ner import attach_posology, attach_values, blood_pressure, dictionary_match, unmapped_drug_candidates
from .sections import find_sections, section_at
from .vocab import Vocabulary


def process_note(text, lexicon, llm=None, relations_out=None):
    """NLP de una nota (ya desidentificada). Devuelve (menciones_mapeadas, sin_mapear).
    Si se pasa la lista `relations_out`, se le añaden las relaciones extraídas (Relation)."""
    mentions = dictionary_match(text, lexicon)
    bp = blood_pressure(text)
    mentions = [m for m in mentions if not any(b.start <= m.start < b.end for b in bp)] + bp
    if llm is not None:
        from .llm import ground
        mentions += ground(text, llm.extract(text), lexicon, mentions)
    mentions += unmapped_drug_candidates(text, mentions)
    mentions.sort(key=lambda m: (m.start, m.concept_id))
    attach_values(text, mentions)
    attach_posology(text, mentions)
    secs = find_sections(text)
    from .context import apply_context
    apply_context(text, mentions, lambda p: section_at(secs, p))
    if relations_out is not None:
        from .relations import extract_relations
        rels = extract_relations(text, mentions)
        if llm is not None:
            rels += llm.relations(text, mentions, rels)
        relations_out.extend(rels)
    return [m for m in mentions if m.concept_id], [m for m in mentions if not m.concept_id]


def _mention_row(mid, note_src, m, text, run_id):
    return {"mention_id": mid, "note_source_id": note_src, "offset_start": m.start, "offset_end": m.end,
            "lexical_variant": m.text, "snippet": text[max(0, m.start - 40):m.end + 40].replace("\n", " "),
            "source_concept_id": m.source_concept_id, "concept_id": m.concept_id, "domain_id": m.domain,
            "assertion": m.assertion, "negated": m.negated, "subject": m.subject, "certainty": m.certainty,
            "temporal": m.temporal, "historical": m.historical, "section": m.section, "method": m.method,
            "value_as_number": m.value, "unit_concept_id": m.unit_concept_id or None,
            "unit_source_value": m.unit_source or None, "sig": m.sig or None,
            "route_concept_id": m.route_concept_id or None, "route_source_value": m.route_source or None,
            "dose_unit_source_value": m.dose_unit or None, "drug_status": m.status or None,
            "triggers": "|".join(m.triggers) or None, "run_id": run_id}


def extract(cfg, base_dir, vocab, staging_dir, llm=None, log=print):
    """Ejecuta desidentificación + NLP y escribe el staging. Devuelve estadísticas."""
    p = lambda k: os.path.join(base_dir, cfg["paths"][k])
    salt = os.environ.get(cfg.get("pseudonymization_salt_env", "OMOP_NLP_SALT"), "").encode()
    if not salt:
        log("AVISO: sin sal de pseudonimización en el entorno; se usa una sal de DEMO.")
        salt = b"demo-salt-no-usar-en-produccion"
    lexicon = vocab.build_lexicon()
    log(f"Vocabulario: {len(vocab.concepts)} conceptos, {sum(len(v) for v in lexicon.entries.values())} entradas de lexicón")
    run_id = uuid.uuid4().hex[:12]
    nlp_system = f"omop-nlp-airgap {__version__} (dict+context{'+llm:' + llm.model if llm else ''})"

    with open(p("notes"), encoding="utf-8", newline="") as f:
        notes = list(csv.DictReader(f))
    stg_notes, stg_mentions, stg_relations, deid_counts = [], [], [], Counter()
    for n in notes:
        text = n["note_text"]
        if cfg.get("deid", True):
            text, c = deidentify(text)
            deid_counts.update(c)
        stg_notes.append({"note_source_id": n["note_source_id"],
                          "person_source_value": pseudonym(n["person_source_value"], salt),
                          "gender_source_value": n["gender"], "year_of_birth": int(n["year_of_birth"]),
                          "visit_source_value": n["visit_type"], "note_date": n["note_date"][:10],
                          "note_title": n["note_title"], "note_text": text, "run_id": run_id})
        rels = []
        mapped, unmapped = process_note(text, lexicon, llm, rels)
        mids = {}
        for m in sorted(mapped + unmapped, key=lambda m: (m.start, m.concept_id)):
            mids[id(m)] = len(stg_mentions) + 1
            stg_mentions.append(_mention_row(mids[id(m)], n["note_source_id"], m, text, run_id))
        for r in rels:
            stg_relations.append({"relation_id": len(stg_relations) + 1, "note_source_id": n["note_source_id"],
                                  "relation_type": r.type, "mention_id_1": mids[id(r.head)],
                                  "mention_id_2": mids[id(r.tail)], "trigger": r.trigger,
                                  "method": r.method, "run_id": run_id})

    staging.write(staging_dir, "stg_run", [{
        "run_id": run_id, "staging_version": staging.STAGING_VERSION, "etl_version": __version__,
        "nlp_system": nlp_system, "nlp_date": dt.date.today().isoformat(),
        "vocabulary_sha256": vocab.checksum(), "notes": len(notes)}])
    staging.write(staging_dir, "stg_note", stg_notes)
    staging.write(staging_dir, "stg_mention", stg_mentions)
    staging.write(staging_dir, "stg_relation", stg_relations)
    log(f"Staging escrito en {staging_dir}: {len(stg_notes)} notas, {len(stg_mentions)} menciones, "
        f"{len(stg_relations)} relaciones")
    return {"deid_replacements": dict(deid_counts)}


def run(cfg, base_dir=".", llm=None, log=print, from_staging=None, cdm_version=None):
    t0 = time.time()
    p = lambda k: os.path.join(base_dir, cfg["paths"][k])
    out_dir = p("output_dir")
    os.makedirs(out_dir, exist_ok=True)
    vcfg = cfg.get("vocabulary", {})
    vocab = Vocabulary(p("vocab_dir"), vcfg.get("vocabularies"), vcfg.get("synonym_languages"))
    report = {"etl_version": __version__}

    if from_staging:
        staging_dir = from_staging
        report["mode"] = "rederive-from-staging"
        log(f"Re-derivación desde staging {staging_dir} (sin NLP)")
    else:
        staging_dir = os.path.join(out_dir, "staging")
        report["mode"] = "full"
        report.update(extract(cfg, base_dir, vocab, staging_dir, llm, log))
    stg = staging.read_all(staging_dir)
    run_info = stg["stg_run"][0]
    if run_info["vocabulary_sha256"] != vocab.checksum():
        log("AVISO: el vocabulario actual difiere del usado en el NLP; la tabla concept no coincidirá "
            "con los concept_id del staging (re-ejecute el NLP o use el mismo vocabulario).")

    from .qa import data_quality, evaluate, evaluate_relations, export_csv
    from .writers import write_cdm
    version = cdm_version or cfg.get("cdm_version", "5.4")
    cdm_dir = os.path.join(out_dir, "cdm_" + version_tag(version))
    os.makedirs(cdm_dir, exist_ok=True)
    con, spec, wstats = write_cdm(stg, os.path.join(cdm_dir, "omop_cdm.sqlite"), version, vocab, cfg)
    log(f"CDM {version} escrito en {cdm_dir} (validado contra la especificación oficial)")

    mentions = stg["stg_mention"]
    unmapped = [m for m in mentions if not m["concept_id"]]
    report.update({
        "cdm_version": version, "cdm_dir": cdm_dir, "staging_dir": staging_dir,
        "staging": {k: run_info[k] for k in ("run_id", "staging_version", "etl_version", "nlp_system", "nlp_date")},
        "nlp_system": run_info["nlp_system"], "vocabulary_sha256": run_info["vocabulary_sha256"],
        "notes": len(stg["stg_note"]),
        "table_counts": {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in wstats["tables"]},
        "truncated_values": wstats["truncated"],
        "mentions_by_domain_assertion": dict(Counter(f"{m['domain_id']}/{m['assertion']}"
                                                     for m in mentions if m["concept_id"])),
        "unmapped_terms": len(unmapped),
        "data_quality": data_quality(con, spec, wstats["tables"]),
    })
    rels = stg["stg_relation"]
    report["relations"] = {"extracted": dict(Counter(r["relation_type"] for r in rels)),
                           "by_method": dict(Counter(r["method"] for r in rels)),
                           "fact_relationship_rows": wstats.get("fact_relationship_rows", 0),
                           "vocabulary_source": wstats.get("relationship_ids_from", "")}
    if cfg["paths"].get("gold") and os.path.exists(p("gold")):
        report["evaluation"] = evaluate(mentions, p("gold"))
    if cfg["paths"].get("gold_relations") and os.path.exists(p("gold_relations")):
        report["relation_evaluation"] = evaluate_relations(mentions, rels, p("gold_relations"))
    export_csv(con, os.path.join(cdm_dir, "csv"))
    with open(os.path.join(out_dir, "unmapped_terms.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["note_source_id", "term", "domain", "method"])
        w.writerows([(m["note_source_id"], m["lexical_variant"], m["domain_id"], m["method"]) for m in unmapped])
    report["elapsed_s"] = round(time.time() - t0, 3)
    with open(os.path.join(out_dir, "run_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    con.close()
    return report
