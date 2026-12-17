"""Writer OMOP CDM v5.4: staging NLP -> filas de tablas CDM v5.4.

Sólo conoce el contrato de staging y los nombres de columna de la v5.4; las
columnas se validan contra la especificación oficial al cargar (writers.write_cdm).
"""
CDM_VERSION = "5.4"
CDM_VERSION_CONCEPT_ID = 756265   # 'OMOP CDM Version 5.4.0': verificar en su Athena
TABLES = ["person", "observation_period", "visit_occurrence", "note", "note_nlp", "condition_occurrence",
          "drug_exposure", "measurement", "observation", "cdm_source"]

EHR, NLP_TYPE = 32817, 32858
UTF8, SPANISH = 32678, 4182511
FAMILY_HX, HISTORY_OF = 4167217, 4214956
VISIT = {"OP": 9202, "IP": 9201, "ER": 9203}
GENDER = {"M": 8507, "F": 8532}


def _modifiers(m):
    parts = [f"assertion={m['assertion']}", f"negated={str(bool(m['negated'])).lower()}",
             f"subject={m['subject']}", f"certainty={m['certainty']}", f"section={m['section'] or ''}",
             f"method={m['method']}"]
    if m["value_as_number"] is not None:
        parts += [f"value={m['value_as_number']:g}", f"unit_concept_id={m['unit_concept_id'] or 0}"]
    if m["drug_status"]:
        parts.append(f"status={m['drug_status']}")
    if m["triggers"]:
        parts.append(f"triggers={m['triggers']}")
    return ";".join(parts)


def derive(stg, cfg):
    """Devuelve ({tabla: [filas]}, [filas de procedencia])."""
    run = stg["stg_run"][0]
    out = {t: [] for t in TABLES}
    prov = []
    ids = {}

    def nid(t):
        ids[t] = ids.get(t, 0) + 1
        return ids[t]

    persons = {}
    by_note = {}
    for m in sorted(stg["stg_mention"], key=lambda r: r["mention_id"]):
        by_note.setdefault(m["note_source_id"], []).append(m)

    for n in stg["stg_note"]:
        psv = n["person_source_value"]
        if psv not in persons:
            pid = nid("person")
            persons[psv] = {"id": pid, "dates": []}
            out["person"].append({"person_id": pid, "gender_concept_id": GENDER.get(n["gender_source_value"], 0),
                                  "year_of_birth": n["year_of_birth"], "race_concept_id": 0,
                                  "ethnicity_concept_id": 0, "person_source_value": psv,
                                  "gender_source_value": n["gender_source_value"], "gender_source_concept_id": 0})
        pid, date = persons[psv]["id"], n["note_date"]
        persons[psv]["dates"].append(date)
        vid = nid("visit_occurrence")
        out["visit_occurrence"].append({"visit_occurrence_id": vid, "person_id": pid,
                                        "visit_concept_id": VISIT.get(n["visit_source_value"], 0),
                                        "visit_start_date": date, "visit_end_date": date,
                                        "visit_type_concept_id": EHR, "visit_source_value": n["visit_source_value"]})
        note_id = nid("note")
        out["note"].append({"note_id": note_id, "person_id": pid, "note_date": date, "note_type_concept_id": EHR,
                            "note_class_concept_id": 0, "note_title": n["note_title"], "note_text": n["note_text"],
                            "encoding_concept_id": UTF8, "language_concept_id": SPANISH,
                            "visit_occurrence_id": vid, "note_source_value": n["note_source_id"]})
        seen = {}
        for m in by_note.get(n["note_source_id"], []):
            nlp_id = nid("note_nlp")
            out["note_nlp"].append({
                "note_nlp_id": nlp_id, "note_id": note_id, "section_concept_id": 0, "snippet": m["snippet"],
                "offset": str(m["offset_start"]), "lexical_variant": m["lexical_variant"],
                "note_nlp_concept_id": m["concept_id"], "note_nlp_source_concept_id": m["source_concept_id"],
                "nlp_system": run["nlp_system"], "nlp_date": run["nlp_date"],
                "term_exists": "Y" if m["assertion"] in ("present", "history") else "N",
                "term_temporal": m["temporal"], "term_modifiers": _modifiers(m)})
            if m["concept_id"]:
                _clinical(out, prov, nid, m, pid, vid, date, seen, nlp_id)

    for i, v in enumerate(persons.values(), 1):
        out["observation_period"].append({"observation_period_id": i, "person_id": v["id"],
                                          "observation_period_start_date": min(v["dates"]),
                                          "observation_period_end_date": max(v["dates"]),
                                          "period_type_concept_id": EHR})
    out["cdm_source"].append({
        "cdm_source_name": cfg.get("cdm_source_name", "Prototipo NLP notas clínicas"),
        "cdm_source_abbreviation": cfg.get("cdm_source_abbreviation", "NLPPROTO"),
        "cdm_holder": cfg.get("cdm_holder", "local"),
        "source_description": "Notas clínicas procesadas con NLP local (air-gapped)",
        "source_release_date": run["nlp_date"], "cdm_release_date": run["nlp_date"],
        "cdm_version": CDM_VERSION, "cdm_version_concept_id": CDM_VERSION_CONCEPT_ID,
        "cdm_etl_reference": f"omop-nlp-airgap {run['etl_version']} | staging v{run['staging_version']} | run {run['run_id']}",
        "vocabulary_version": (run["vocabulary_sha256"] or "")[:20]})
    return out, prov


def _clinical(out, prov, nid, m, pid, vid, date, seen, nlp_id):
    """Reglas de enrutado de menciones a tablas clínicas (ver README)."""
    a, dom = m["assertion"], m["domain_id"]
    if dom == "Condition":
        if a == "present":
            table, row = "condition_occurrence", {
                "person_id": pid, "condition_concept_id": m["concept_id"], "condition_start_date": date,
                "condition_type_concept_id": NLP_TYPE, "visit_occurrence_id": vid,
                "condition_source_value": m["lexical_variant"], "condition_source_concept_id": m["source_concept_id"],
                "condition_status_source_value": "antecedente" if m["temporal"] == "past" else None}
            key = (table, m["concept_id"])
        elif a in ("family", "history") and not m["negated"]:
            table, row = "observation", {
                "person_id": pid, "observation_concept_id": FAMILY_HX if a == "family" else HISTORY_OF,
                "observation_date": date, "observation_type_concept_id": NLP_TYPE,
                "value_as_concept_id": m["concept_id"], "visit_occurrence_id": vid,
                "observation_source_value": m["lexical_variant"],
                "observation_source_concept_id": m["source_concept_id"]}
            key = (table, a, m["concept_id"])
        else:
            return
    elif dom == "Drug" and a in ("present", "history"):
        table, row = "drug_exposure", {
            "person_id": pid, "drug_concept_id": m["concept_id"], "drug_exposure_start_date": date,
            "drug_exposure_end_date": date, "drug_type_concept_id": NLP_TYPE,
            "stop_reason": "suspendido en nota" if m["drug_status"] == "stopped" else None, "sig": m["sig"],
            "route_concept_id": m["route_concept_id"] or 0, "route_source_value": m["route_source_value"],
            "visit_occurrence_id": vid, "drug_source_value": m["lexical_variant"],
            "drug_source_concept_id": m["source_concept_id"], "dose_unit_source_value": m["dose_unit_source_value"]}
        key = (table, m["concept_id"])
    elif dom == "Measurement" and m["value_as_number"] is not None and not m["negated"]:
        table, row = "measurement", {
            "person_id": pid, "measurement_concept_id": m["concept_id"], "measurement_date": date,
            "measurement_type_concept_id": NLP_TYPE, "value_as_number": m["value_as_number"],
            "unit_concept_id": m["unit_concept_id"] or 0, "visit_occurrence_id": vid,
            "measurement_source_value": m["lexical_variant"], "measurement_source_concept_id": m["source_concept_id"],
            "unit_source_value": m["unit_source_value"], "value_source_value": f"{m['value_as_number']:g}"}
        key = (table, m["concept_id"], m["value_as_number"])
    else:
        return
    if key not in seen:   # deduplicar por nota; la procedencia conserva todas las menciones
        rid = nid(table)
        out[table].append({f"{table}_id": rid, **{k: v for k, v in row.items() if v is not None}})
        seen[key] = rid
    prov.append({"cdm_table": table, "cdm_row_id": seen[key], "note_nlp_id": nlp_id})
