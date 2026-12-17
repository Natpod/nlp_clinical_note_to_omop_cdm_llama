"""Red con proxy / mirror interno: decisión de proxy, NO_PROXY, mirrors, verificación y respaldo local."""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from omop_nlp.netconfig import NetConfig, mask  # noqa: E402
from omop_nlp.offline import enforce_offline  # noqa: E402
import fetch_assets  # noqa: E402

enforce_offline()          # cualquier salida real fuera de loopback falla: simula "sin acceso"
GOOD = b"cdmTableName,cdmFieldName\nperson,person_id\n"
GOOD_SHA = hashlib.sha256(GOOD).hexdigest()


def server(handler_body):
    """Servidor HTTP local. handler_body(path) -> (status, bytes). Registra las rutas pedidas."""
    log = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            log.append(self.path)
            status, body = handler_body(self.path)
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, log


class TestNetConfig(unittest.TestCase):
    def test_only_http_proxy_is_used_for_https(self):
        n = NetConfig({"HTTP_PROXY": "http://proxy.hosp:3128"})
        self.assertEqual(n.proxy_for("https://raw.githubusercontent.com/x"), "http://proxy.hosp:3128")
        self.assertTrue(n.https_from_http)
        n = NetConfig({"HTTP_PROXY": "http://p:3128", "OMOP_HTTPS_VIA_HTTP_PROXY": "0"})
        self.assertIsNone(n.proxy_for("https://x.org/"))

    def test_lowercase_wins(self):
        n = NetConfig({"HTTP_PROXY": "http://MAYUS:1", "http_proxy": "http://minus:2"})
        self.assertEqual(n.http_proxy, "http://minus:2")

    def test_no_proxy_matching(self):
        n = NetConfig({"http_proxy": "http://p:1", "no_proxy": ".hospital.local,nexus.int,10.0.0.0/8,repo.x:8443"})
        self.assertIsNone(n.proxy_for("http://a.b.hospital.local/"))
        self.assertIsNone(n.proxy_for("http://hospital.local/"))
        self.assertIsNone(n.proxy_for("http://nexus.int/"))
        self.assertIsNone(n.proxy_for("http://sub.nexus.int/"))
        self.assertIsNone(n.proxy_for("http://10.20.30.40/"))
        self.assertIsNone(n.proxy_for("http://repo.x:8443/"))
        self.assertEqual(n.proxy_for("http://repo.x:80/"), "http://p:1")
        self.assertEqual(n.proxy_for("http://otronexus.int/"), "http://p:1")
        self.assertEqual(n.proxy_for("http://11.0.0.1/"), "http://p:1")
        self.assertIsNone(NetConfig({"http_proxy": "http://p:1", "NO_PROXY": "*"}).proxy_for("http://x/"))

    def test_loopback_never_proxied(self):
        n = NetConfig({"http_proxy": "http://p:1", "no_proxy": ""})
        for u in ("http://127.0.0.1:8080/v1", "http://localhost/", "http://[::1]:80/", "http://127.9.9.9/"):
            self.assertIsNone(n.proxy_for(u), u)

    def test_mask_and_mirrors(self):
        self.assertEqual(mask("http://user:s3cr3t@proxy:3128"), "http://***@proxy:3128")
        n = NetConfig({"OMOP_MIRRORS": "https://raw.githubusercontent.com/=https://nexus.int/gh/;https://x/=https://y/"})
        self.assertEqual(n.candidates("https://raw.githubusercontent.com/a/b.csv"),
                         ["https://nexus.int/gh/a/b.csv", "https://raw.githubusercontent.com/a/b.csv"])
        n = NetConfig({"OMOP_MIRRORS": "https://raw.githubusercontent.com/=https://nexus.int/gh/", "OMOP_MIRROR_ONLY": "1"})
        self.assertEqual(n.candidates("https://raw.githubusercontent.com/a"), ["https://nexus.int/gh/a"])
        self.assertNotIn("s3cr3t", json.dumps(NetConfig({"http_proxy": "http://u:s3cr3t@p:1"}).describe()))

    def test_subprocess_env_derives_https(self):
        env = NetConfig({"HTTP_PROXY": "http://p:3128", "NO_PROXY": "a,b"}).subprocess_env({})
        for k in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY"):
            self.assertEqual(env[k], "http://p:3128")
        self.assertEqual(env["no_proxy"], "a,b")


class TestLLMNeverViaProxy(unittest.TestCase):
    def test_clinical_text_does_not_reach_proxy(self):
        from omop_nlp.llm import LocalLLM
        srv, log = server(lambda p: (200, b"{}"))
        saved = {k: os.environ.get(k) for k in ("http_proxy", "HTTP_PROXY", "no_proxy", "NO_PROXY")}
        try:
            os.environ["http_proxy"] = os.environ["HTTP_PROXY"] = f"http://127.0.0.1:{srv.server_port}"
            os.environ["no_proxy"] = os.environ["NO_PROXY"] = "localhost"      # sin 127.0.0.1
            with self.assertRaises(Exception):
                LocalLLM("http://127.0.0.1:9/v1", "m", timeout_s=2).complete("texto clínico")
            self.assertEqual(log, [], "el prompt llegó al proxy")
        finally:
            srv.shutdown()
            srv.server_close()
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


class TestFetchAssets(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()
        shutil.rmtree(self.root)

    def srv(self, fn):
        s, log = server(fn)
        self.servers.append(s)
        return f"http://127.0.0.1:{s.server_port}", log

    def asset(self, url="https://upstream.example.org/spec.csv", **kw):
        return {"name": "spec", "url": url, "dest": "cdm_spec/v9/spec.csv", "sha256": GOOD_SHA, "required": True, **kw}

    def local_copy(self, content=GOOD):
        p = os.path.join(self.root, "cdm_spec", "v9")
        os.makedirs(p, exist_ok=True)
        with open(os.path.join(p, "spec.csv"), "wb") as f:
            f.write(content)

    def test_mirror_first(self):
        base, log = self.srv(lambda p: (200, GOOD))
        net = NetConfig({"OMOP_MIRRORS": f"https://upstream.example.org/={base}/mirror/"})
        r = fetch_assets.resolve(self.asset(), net, 5, self.root)
        self.assertEqual((r["status"], r["via"]), ("descargado", "directo"))
        self.assertEqual(log, ["/mirror/spec.csv"])

    def test_through_proxy(self):
        proxy, log = self.srv(lambda p: (200, GOOD))      # proxy falso: recibe la URI absoluta
        net = NetConfig({"http_proxy": proxy})
        r = fetch_assets.resolve(self.asset("http://repo.hospital.test/spec.csv"), net, 5, self.root)
        self.assertEqual(r["status"], "descargado")
        self.assertEqual(log, ["http://repo.hospital.test/spec.csv"])

    def test_no_proxy_bypass_then_local_fallback(self):
        proxy, log = self.srv(lambda p: (200, GOOD))
        self.local_copy()
        net = NetConfig({"http_proxy": proxy, "no_proxy": ".hospital.test"})
        r = fetch_assets.resolve(self.asset("http://repo.hospital.test/spec.csv"), net, 5, self.root)
        self.assertEqual(log, [], "NO_PROXY no se respetó")
        self.assertEqual(r["status"], "copia local (sha256 OK)")
        self.assertEqual(r["attempts"][0]["via"], "directo")

    def test_corrupt_mirror_rejected_then_next_candidate(self):
        bad, _ = self.srv(lambda p: (200, b"manipulado"))
        good, _ = self.srv(lambda p: (200, GOOD))
        net = NetConfig({"OMOP_MIRRORS": f"https://upstream.example.org/={bad}/;https://upstream.example.org/={good}/"})
        r = fetch_assets.resolve(self.asset(), net, 5, self.root)
        self.assertEqual(r["status"], "descargado")
        self.assertIn("sha256 distinto", r["attempts"][0]["error"])

    def test_http_error_and_missing(self):
        base, _ = self.srv(lambda p: (404, b"no"))
        net = NetConfig({"OMOP_MIRRORS": f"https://upstream.example.org/={base}/", "OMOP_MIRROR_ONLY": "1"})
        self.assertEqual(fetch_assets.resolve(self.asset(), net, 5, self.root)["status"], "FALTA")
        self.local_copy(b"copia alterada")
        self.assertEqual(fetch_assets.resolve(self.asset(), net, 5, self.root)["status"], "HASH DISTINTO")

    def test_zip_traversal_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("../fuera.txt", "x")
        base, _ = self.srv(lambda p: (200, buf.getvalue()))
        a = {"name": "v", "url": f"{base}/v.zip", "dest": "vocab_full", "extract": "zip"}
        r = fetch_assets.resolve(a, NetConfig({}), 5, self.root)
        self.assertEqual(r["status"], "FALTA")
        self.assertIn("fuera del destino", r["attempts"][0]["error"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "fuera.txt")))


if __name__ == "__main__":
    unittest.main()
