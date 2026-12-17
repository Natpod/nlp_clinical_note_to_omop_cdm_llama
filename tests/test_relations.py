"""Relaciones entre entidades: reglas, staging, FACT_RELATIONSHIP, QA y camino LLM."""
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys; sys.path.insert(0, ROOT)

from omop_nlp.offline import enforce_offline
from omop_nlp.pipeline import process_note, run
from omop_nlp.vocab import Vocabulary

enforce_offline()
VOCAB = Vocabulary(os.path.join(ROOT, "vocab"))
LEX = VOCAB.build_lexicon()
IBU, ENALAPRIL, PARACETAMOL, APIXABAN = 1177480, 1341927, 1125315, 43013024
ARTROSIS, HTA, HEMORRAGIA, FIEBRE, NEUMONIA, FA, DM2 = 80180, 320128, 192671, 437663, 255848, 313217, 201826


def rels(text, llm=None):
    out = []
    process_note(text, LEX, llm, out)
    return {(r.type, r.head.concept_id, r.tail.concept_id) for r in out}


class TestRules(unittest.TestCase):
    def test_r1_condition_treated_with_drug(self):
        self.assertEqual(rels("HTA en tratamiento con enalapril."), {("indication", ENALAPRIL, HTA)})
        self.assertEqual(rels("Artrosis tratada con ibuprofeno."), {("indication", IBU, ARTROSIS)})

    def test_r1_coordination(self):
        self.assertEqual(rels("HTA en tratamiento con enalapril e ibuprofeno."),
                         {("indication", ENALAPRIL, HTA), ("indication", IBU, HTA)})

    def test_r2_drug_for_condition_with_posology(self):
        self.assertEqual(rels("Paracetamol 1 g cada 8 h para la artrosis."), {("indication", PARACETAMOL, ARTROSIS)})
        self.assertEqual(rels("Paracetamol 1 g cada 8 h si fiebre."), {("indication", PARACETAMOL, FIEBRE)})

    def test_r3_adverse_effect(self):
        self.assertEqual(rels("Hemorragia digestiva secundaria a ibuprofeno."), {("adverse_effect", IBU, HEMORRAGIA)})

    def test_r4_drug_causes_condition(self):
        self.assertEqual(rels("El ibuprofeno le provocó una hemorragia digestiva."),
                         {("adverse_effect", IBU, HEMORRAGIA)})

    def test_r5_due_to(self):
        self.assertEqual(rels("Fiebre secundaria a neumonía."), {("due_to", FIEBRE, NEUMONIA)})
        self.assertEqual(rels("Fiebre en el contexto de neumonía."), {("due_to", FIEBRE, NEUMONIA)})

    def test_no_relation_without_trigger(self):
        self.assertEqual(rels("Paciente con DM2 e HTA. Enalapril 10 mg cada 24 h."), set())
        self.assertEqual(rels("Artrosis. Ibuprofeno 600 mg."), set())

    def test_no_relation_across_sentences(self):
        self.assertEqual(rels("Artrosis en tratamiento. Con ibuprofeno."), set())

    def test_negated_endpoint_is_not_related(self):
        self.assertEqual(rels("No fiebre secundaria a neumonía."), set())

    def test_stopped_drug_is_not_an_indication(self):
        self.assertEqual(rels("Suspender ibuprofeno por artrosis."), set())

    def test_time_expression_is_not_an_indication(self):
        self.assertEqual(rels("Atorvastatina 40 mg por la noche."), set())


class FakeRelLLM(BaseHTTPRequestHandler):
    """Responde a la petición de relaciones con una válida, una con dominios incoherentes
    (fármaco como 'due_to') y una con índice inexistente: sólo la primera debe sobrevivir."""
    def do_POST(self):
        prompt = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"][0]["content"]
        if "relaciones clínicas" in prompt:
            ents = [l for l in prompt.split("Entidades:")[1].split("Informe:")[0].strip().splitlines()]
            idx = {l.split("«")[1].split("»")[0].lower(): int(l.split(".")[0]) for l in ents}
            content = json.dumps([{"head": idx["ibuprofeno"], "tail": idx["artrosis"], "type": "indication"},
                                  {"head": idx["ibuprofeno"], "tail": idx["artrosis"], "type": "due_to"},
                                  {"head": 99, "tail": 0, "type": "indication"}])
        else:
            content = "[]"
        body = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class TestLLMRelations(unittest.TestCase):
    def test_llm_relations_are_grounded_and_validated(self):
        from omop_nlp.llm import LocalLLM
        srv = HTTPServer(("127.0.0.1", 0), FakeRelLLM)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            llm = LocalLLM(f"http://127.0.0.1:{srv.server_port}/v1", "fake")
            out = []
            process_note("Artrosis. Toma ibuprofeno a diario.", LEX, llm, out)
            self.assertEqual([(r.type, r.head.concept_id, r.tail.concept_id, r.method) for r in out],
                             [("indication", IBU, ARTROSIS, "llm")])
        finally:
            srv.shutdown()
            srv.server_close()


class TestFactRelationship(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        with open(os.path.join(ROOT, "config.json")) as f:
            cfg = json.load(f)
        cfg["paths"] = {k: os.path.join(ROOT, v) for k, v in cfg["paths"].items()}
        cfg["paths"]["output_dir"] = cls.tmp
        cls.cfg = cfg
        cls.rep = run(cfg, log=lambda *a: None)
        cls.con = sqlite3.connect(os.path.join(cls.tmp, "cdm_v54", "omop_cdm.sqlite"))

    @classmethod
    def tearDownClass(cls):
        cls.con.close()
        shutil.rmtree(cls.tmp)

    def q(self, sql, *a):
        return self.con.execute(sql, a).fetchall()

    def test_relation_evaluation_against_gold(self):
        self.assertEqual(self.rep["relation_evaluation"]["overall"]["f1"], 1.0, self.rep["relation_evaluation"])

    def test_dq_checks_pass_and_include_relationship_checks(self):
        names = [d["check"] for d in self.rep["data_quality"]]
        self.assertIn("fact_relationship: cada fila tiene su relación inversa", names)
        self.assertTrue(all(d["status"] == "PASS" for d in self.rep["data_quality"]))

    def test_adverse_effect_is_bidirectional(self):
        rows = self.q("""SELECT f.domain_concept_id_1, f.relationship_concept_id FROM fact_relationship f
                         JOIN drug_exposure d ON f.domain_concept_id_1=13 AND d.drug_exposure_id=f.fact_id_1
                         JOIN condition_occurrence c ON f.domain_concept_id_2=19 AND c.condition_occurrence_id=f.fact_id_2
                         WHERE d.drug_concept_id=? AND c.condition_concept_id=?""", IBU, HEMORRAGIA)
        self.assertEqual(rows, [(13, VOCAB.relationship_concept_id("Causes"))])
        inv = self.q("""SELECT COUNT(*) FROM fact_relationship f JOIN condition_occurrence c
                        ON f.domain_concept_id_1=19 AND c.condition_occurrence_id=f.fact_id_1
                        WHERE c.condition_concept_id=? AND f.relationship_concept_id=?""",
                     HEMORRAGIA, VOCAB.relationship_concept_id("Caused by"))
        self.assertEqual(inv, [(1,)])

    def test_hypothetical_endpoint_is_not_materialized(self):
        # «Paracetamol ... si fiebre» (nota 2): está en staging pero la fiebre no es un hecho.
        self.assertEqual(self.rep["relations"]["extracted"]["indication"], 5)
        self.assertEqual(self.rep["relations"]["fact_relationship_rows"], 12)

    def test_head_note_nlp_is_annotated(self):
        mods = [r[0] for r in self.q("SELECT term_modifiers FROM note_nlp WHERE term_modifiers LIKE '%rel=due_to%'")]
        self.assertEqual(len(mods), 1)

    def test_fallback_without_relationship_table(self):
        from omop_nlp.writers import cdm54
        v = Vocabulary(os.path.join(ROOT, "vocab"))
        v.relationships, v.domains = {}, {}
        rel, dom, src = cdm54._concept_ids(v)
        self.assertEqual((rel["May treat"], dom["Drug"], src), (44818734, 13, "fallback"))

    def test_staging_v1_still_readable(self):
        from omop_nlp import staging
        sdir = os.path.join(self.tmp, "staging")
        tmp_v1 = os.path.join(self.tmp, "staging_v1")
        shutil.copytree(sdir, tmp_v1)
        os.remove(os.path.join(tmp_v1, "stg_relation.csv"))
        r = staging.read(tmp_v1, "stg_run")[0]
        staging.write(tmp_v1, "stg_run", [{**r, "staging_version": "1"}])
        self.assertEqual(staging.read_all(tmp_v1)["stg_relation"], [])
        rep = run({**self.cfg, "paths": {**self.cfg["paths"], "output_dir": os.path.join(self.tmp, "v1")}},
                  log=lambda *a: None, from_staging=tmp_v1)
        self.assertEqual(rep["relations"]["fact_relationship_rows"], 0)
        self.assertTrue(all(d["status"] == "PASS" for d in rep["data_quality"]))


if __name__ == "__main__":
    unittest.main()
