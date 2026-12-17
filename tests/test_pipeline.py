import json
import os
import shutil
import socket
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys; sys.path.insert(0, ROOT)

from omop_nlp.deid import deidentify
from omop_nlp.offline import OfflineViolation, enforce_offline
from omop_nlp.pipeline import process_note, run
from omop_nlp.textutil import fold
from omop_nlp.vocab import Vocabulary

enforce_offline()
VOCAB = Vocabulary(os.path.join(ROOT, "vocab"))
LEX = VOCAB.build_lexicon()


def find(ms, cid):
    return [m for m in ms if m.concept_id == cid]


class TestNLP(unittest.TestCase):
    def test_fold_preserves_length(self):
        s = "Exploración física: Tª 36,5 ºC, ÁCIDO acetilsalicílico"
        self.assertEqual(len(fold(s)), len(s))

    def test_negation_list_and_sentence_boundary(self):
        ms, _ = process_note("No HTA ni DM2. Asma en la infancia.", LEX)
        self.assertEqual(find(ms, 320128)[0].assertion, "negated")
        self.assertEqual(find(ms, 201826)[0].assertion, "negated")
        self.assertEqual(find(ms, 317009)[0].assertion, "history")

    def test_post_no_is_not_negation(self):
        ms, _ = process_note("Hipertensión arterial no controlada.", LEX)
        self.assertEqual(find(ms, 320128)[0].assertion, "present")

    def test_family_and_uncertain(self):
        ms, _ = process_note("Antecedentes familiares: padre con HTA.\nJuicio clínico: posible neumonía.", LEX)
        self.assertEqual(find(ms, 320128)[0].assertion, "family")
        self.assertEqual(find(ms, 255848)[0].assertion, "uncertain")

    def test_local_source_concept_maps_to_standard(self):
        m = find(process_note("Paciente con DM2.", LEX)[0], 201826)[0]
        self.assertEqual(m.source_concept_id, 2000000001)

    def test_abbreviation_case_sensitive(self):
        ms, _ = process_note("Se toma la fc en reposo.", LEX)   # 'fc' minúscula no es FC
        self.assertFalse(find(ms, 3027018))

    def test_blood_pressure_and_units(self):
        ms, _ = process_note("TA 145/90 mmHg, HbA1c 7,8 %.", LEX)
        self.assertEqual(find(ms, 3004249)[0].value, 145)
        self.assertEqual(find(ms, 3012888)[0].value, 90)
        h = find(ms, 3004410)[0]
        self.assertEqual((h.value, h.unit_concept_id), (7.8, 8554))

    def test_posology_and_unmapped(self):
        ms, un = process_note("Tratamiento: Furosemida 40 mg iv. Omeprazol 20 mg.", LEX)
        f = find(ms, 956874)[0]
        self.assertEqual((f.route_concept_id, f.dose_unit), (4171047, "mg"))
        self.assertEqual([u.text for u in un], ["Omeprazol"])

    def test_deid(self):
        t, c = deidentify("Paciente: Ana Ruiz López. DNI 12345678Z. Tel 600123456. a.b@x.es. Dra. Gil")
        for leak in ("Ana", "Ruiz", "12345678Z", "600123456", "a.b@x.es", "Gil"):
            self.assertNotIn(leak, t)


class TestAirgap(unittest.TestCase):
    def test_outbound_blocked(self):
        with self.assertRaises(OfflineViolation):
            socket.create_connection(("example.org", 443), timeout=2)
        with socket.socket() as s, self.assertRaises(OfflineViolation):
            s.connect(("8.8.8.8", 53))

    def test_llm_must_be_local(self):
        from omop_nlp.llm import LocalLLM
        with self.assertRaises(ValueError):
            LocalLLM("https://api.example.com/v1", "m")


class TestCdmSpec(unittest.TestCase):
    def setUp(self):
        from omop_nlp.cdm_spec import CdmSpec
        self.spec = CdmSpec("5.4")

    def test_spec_loaded_and_reserved_word_normalized(self):
        self.assertIn("offset", self.spec.columns("note_nlp"))
        self.assertTrue(next(f for f in self.spec.fields("person") if f.name == "person_id").required)
        ddl = self.spec.sqlite_ddl(["person"])
        for c in self.spec.columns("person"):
            self.assertIn(f'"{c}"', ddl)

    def test_conform_rejects_and_truncates(self):
        from omop_nlp.cdm_spec import SpecError
        base = {"drug_exposure_id": 1, "person_id": 1, "drug_concept_id": 1, "drug_exposure_start_date": "2026-01-01",
                "drug_exposure_end_date": "2026-01-01", "drug_type_concept_id": 32858}
        with self.assertRaises(SpecError):
            self.spec.conform("drug_exposure", {**base, "columna_inventada": 1}, {})
        with self.assertRaises(SpecError):
            self.spec.conform("drug_exposure", {k: v for k, v in base.items() if k != "person_id"}, {})
        stats = {}
        row = self.spec.conform("drug_exposure", {**base, "stop_reason": "x" * 30}, stats)
        self.assertEqual(stats, {"drug_exposure.stop_reason": 1})
        self.assertIn("x" * 20, row)

    def test_unknown_version(self):
        from omop_nlp.cdm_spec import CdmSpec, SpecError
        from omop_nlp.writers import get_writer
        with self.assertRaises(SpecError):
            CdmSpec("9.9")
        with self.assertRaises(SpecError):
            get_writer("9.9")

    def test_writer_tables_exist_in_spec(self):
        from omop_nlp.writers import WRITERS
        from omop_nlp.cdm_spec import CdmSpec
        for version, w in WRITERS.items():
            spec = CdmSpec(version)
            for t in w.TABLES:
                self.assertIn(t, spec.tables, f"{t} no está en la spec {version}")


class TestStagingAndVersioning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        with open(os.path.join(ROOT, "config.json")) as f:
            self.cfg = json.load(f)
        self.cfg["paths"] = {k: os.path.join(ROOT, v) for k, v in self.cfg["paths"].items()}

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _cfg(self, out):
        return {**self.cfg, "paths": {**self.cfg["paths"], "output_dir": os.path.join(self.tmp, out)}}

    def test_rederive_from_staging_is_identical(self):
        run(self._cfg("a"), log=lambda *a: None)
        rep = run(self._cfg("b"), log=lambda *a: None, from_staging=os.path.join(self.tmp, "a", "staging"))
        self.assertEqual(rep["mode"], "rederive-from-staging")
        da, db = (os.path.join(self.tmp, x, "cdm_v54", "csv") for x in "ab")
        self.assertEqual(sorted(os.listdir(da)), sorted(os.listdir(db)))
        for fn in os.listdir(da):
            with open(os.path.join(da, fn), "rb") as fa, open(os.path.join(db, fn), "rb") as fb:
                self.assertEqual(fa.read(), fb.read(), fn)

    def test_staging_version_is_checked(self):
        from omop_nlp import staging
        run(self._cfg("a"), log=lambda *a: None)
        sdir = os.path.join(self.tmp, "a", "staging")
        r = staging.read(sdir, "stg_run")[0]
        staging.write(sdir, "stg_run", [{**r, "staging_version": "999"}])
        with self.assertRaises(ValueError):
            staging.read_all(sdir)

    def test_spec_checks_detect_wrong_domain(self):
        from omop_nlp.cdm_spec import CdmSpec
        from omop_nlp.qa import data_quality
        from omop_nlp.writers import WRITERS, EXTENSION_TABLES
        run(self._cfg("a"), log=lambda *a: None)
        con = sqlite3.connect(os.path.join(self.tmp, "a", "cdm_v54", "omop_cdm.sqlite"))
        con.execute("UPDATE condition_occurrence SET condition_concept_id=1503297 WHERE condition_occurrence_id=1")  # metformina
        res = data_quality(con, CdmSpec("5.4"), WRITERS["5.4"].TABLES + EXTENSION_TABLES)
        con.close()
        failed = [d["check"] for d in res if d["status"] == "FAIL"]
        self.assertIn("[spec] condition_occurrence.condition_concept_id ∈ dominio Condition (o 0)", failed)


class FakeLLM(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        items = [{"text": "Troponina", "type": "measurement"}, {"text": "fiebre", "type": "condition"},
                 {"text": "neumonía", "type": "condition"}]
        body = json.dumps({"choices": [{"message": {"content": "```json\n" + json.dumps(items) + "\n```"}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class TestEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        with open(os.path.join(ROOT, "config.json")) as f:
            self.cfg = json.load(f)
        self.cfg["paths"] = {k: os.path.join(ROOT, v) for k, v in self.cfg["paths"].items()}
        self.cfg["paths"]["output_dir"] = self.tmp

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_full_run(self):
        rep = run(self.cfg, log=lambda *a: None)
        self.assertTrue(all(d["status"] == "PASS" for d in rep["data_quality"]),
                        [d for d in rep["data_quality"] if d["status"] != "PASS"])
        self.assertGreaterEqual(rep["evaluation"]["overall"]["f1"], 0.9)
        self.assertEqual(rep["truncated_values"], {})
        con = sqlite3.connect(os.path.join(self.tmp, "cdm_v54", "omop_cdm.sqlite"))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM condition_occurrence WHERE condition_concept_id=4329847").fetchone()[0], 1)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM observation WHERE observation_concept_id=4167217").fetchone()[0], 4)
        self.assertIsNone(con.execute("SELECT 1 FROM note WHERE note_text LIKE '%Pérez%'").fetchone())
        con.close()

    def test_llm_path_with_local_fake_server(self):
        from omop_nlp.llm import LocalLLM
        srv = HTTPServer(("127.0.0.1", 0), FakeLLM)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            llm = LocalLLM(f"http://127.0.0.1:{srv.server_port}/v1", "fake")
            ms, un = process_note("Troponina elevada. Niega fiebre.", LEX, llm)
            self.assertEqual(find(ms, 437663)[0].assertion, "negated")       # ya detectada por diccionario
            self.assertIn("Troponina", [u.text for u in un])                   # propuesta LLM no normalizable
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
