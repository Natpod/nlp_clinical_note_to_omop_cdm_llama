#!/usr/bin/env python3
"""Obtiene/verifica los recursos externos del proyecto a través de mirror interno o proxy,
dejando como RESPALDO las copias locales actuales (verificadas por sha256).

  python3 tools/fetch_assets.py                    # todos los recursos habilitados
  python3 tools/fetch_assets.py --check            # sólo diagnóstico de red (no escribe nada)
  python3 tools/fetch_assets.py --only cdm_spec     # por prefijo de nombre
  python3 tools/fetch_assets.py --only llm_model_gguf   # un recurso deshabilitado, nombrado explícitamente
  python3 tools/fetch_assets.py --cdm-spec 5.5 --ref <commit>   # añade la especificación de otra versión

Código de salida: 0 si todos los recursos obligatorios están disponibles (descargados o copia local
verificada), 1 si falta alguno o su hash no coincide.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from omop_nlp.netconfig import NetConfig, mask  # noqa: E402

MANIFEST = os.path.join(ROOT, "tools", "assets.json")
UA = {"User-Agent": "omop-nlp-airgap-fetch"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(net, url, dst, timeout):
    req = urllib.request.Request(url, headers=UA)
    with net.opener(url).open(req, timeout=timeout) as r, open(dst, "wb") as f:
        shutil.copyfileobj(r, f)


def _safe_extract(zip_path, dest_dir):
    root = os.path.realpath(dest_dir)
    with zipfile.ZipFile(zip_path) as z:
        for m in z.infolist():
            target = os.path.realpath(os.path.join(dest_dir, m.filename))
            if not (target == root or target.startswith(root + os.sep)):
                raise ValueError(f"entrada de zip fuera del destino: {m.filename}")
        z.extractall(dest_dir)


def _local_ok(asset, dest):
    if not os.path.exists(dest) or (os.path.isdir(dest) and not os.listdir(dest)):
        return "FALTA", None
    exp = asset.get("sha256")
    if exp and os.path.isfile(dest):
        return ("copia local (sha256 OK)", None) if sha256_file(dest) == exp else ("HASH DISTINTO", "copia local no coincide")
    return "copia local (sin verificar)", None


def resolve(asset, net, timeout=60, root=ROOT):
    dest = os.path.join(root, asset["dest"])
    os.makedirs(os.path.dirname(dest) or root, exist_ok=True)
    attempts = []
    for cand in (net.candidates(asset["url"]) if asset.get("url") else []):
        via = mask(net.proxy_for(cand)) or "directo"
        fd, tmp = tempfile.mkstemp(prefix=".dl_", dir=os.path.dirname(dest) or root)
        os.close(fd)
        try:
            _download(net, cand, tmp, timeout)
            got = sha256_file(tmp)
            if asset.get("sha256") and got != asset["sha256"]:
                raise ValueError(f"sha256 distinto ({got[:12]}… ≠ {asset['sha256'][:12]}…)")
            if asset.get("extract") == "zip":
                stage = tempfile.mkdtemp(prefix=".ex_", dir=os.path.dirname(dest) or root)
                _safe_extract(tmp, stage)
                shutil.rmtree(dest, ignore_errors=True)
                os.replace(stage, dest)
            else:
                os.replace(tmp, dest)
            return {"name": asset["name"], "status": "descargado", "source": mask(cand), "via": via,
                    "sha256": got, "attempts": attempts}
        except Exception as e:      # red, HTTP, TLS, guarda air-gap, hash: se prueba el siguiente
            attempts.append({"url": mask(cand), "via": via, "error": f"{type(e).__name__}: {e}"[:200]})
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    status, err = _local_ok(asset, dest)
    return {"name": asset["name"], "status": status, "source": asset["dest"], "via": "-",
            "attempts": attempts, **({"error": err} if err else {})}


def check(net, assets, timeout=15):
    print(json.dumps(net.describe(), ensure_ascii=False, indent=2))
    for a in assets:
        for cand in (net.candidates(a["url"]) if a.get("url") else []):
            via = mask(net.proxy_for(cand)) or "directo"
            try:
                req = urllib.request.Request(cand, headers={**UA, "Range": "bytes=0-0"})
                with net.opener(cand).open(req, timeout=timeout) as r:
                    res = f"HTTP {r.status}"
            except Exception as e:
                res = f"{type(e).__name__}: {str(e)[:90]}"
            print(f"  {a['name']:<22} {mask(cand)[:70]:<70} vía {via:<26} → {res}")


def load_manifest():
    with open(MANIFEST, encoding="utf-8") as f:
        return json.load(f)


def save_manifest(m):
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
        f.write("\n")


def cdm_spec_assets(net, version, ref):
    if not ref:
        try:
            out = subprocess.run(["git", "ls-remote", "https://github.com/OHDSI/CommonDataModel", "refs/heads/main"],
                                 capture_output=True, text=True, timeout=60, env=net.subprocess_env())
            ref = out.stdout.split()[0] if out.returncode == 0 and out.stdout else None
        except Exception:
            ref = None
        if not ref:
            sys.exit("No se pudo resolver el commit de OHDSI/CommonDataModel (¿sin acceso?): indique --ref")
    base = f"https://raw.githubusercontent.com/OHDSI/CommonDataModel/{ref}/inst/csv"
    return ref, [{"name": f"cdm_spec_v{version}_{kind.lower()}", "url": f"{base}/OMOP_CDMv{version}_{kind}_Level.csv",
                  "dest": f"cdm_spec/v{version}/OMOP_CDMv{version}_{kind}_Level.csv", "sha256": "", "required": True}
                 for kind in ("Field", "Table")]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", help="prefijos de nombre (incluye recursos deshabilitados nombrados)")
    ap.add_argument("--check", action="store_true", help="sólo diagnosticar red y alcance de cada URL")
    ap.add_argument("--cdm-spec", metavar="VERSION", help="descargar la especificación de esta versión del CDM")
    ap.add_argument("--ref", help="commit/tag de OHDSI/CommonDataModel para --cdm-spec")
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--json", action="store_true", help="salida JSON")
    ap.add_argument("--report", metavar="FICHERO", help="además, guardar el resultado (JSON, sin credenciales)")
    ap.add_argument("--print-env", action="store_true",
                    help="imprimir 'export ...' con el entorno de proxy normalizado para git/pip/curl y salir")
    a = ap.parse_args()

    net = NetConfig()
    if a.print_env:
        import shlex
        env = net.subprocess_env({})
        for k in sorted(env):
            print(f"export {k}={shlex.quote(env[k])}")
        return 0
    manifest = load_manifest()
    if a.cdm_spec:
        ref, assets = cdm_spec_assets(net, a.cdm_spec, a.ref)
    else:
        assets = [x for x in manifest["assets"]
                  if (a.only and any(x["name"].startswith(p) for p in a.only))
                  or (not a.only and x.get("enabled", True))]
    if a.check:
        check(net, assets)
        return 0

    results = [resolve(x, net, a.timeout) for x in assets]
    if a.cdm_spec and all(r["status"] == "descargado" for r in results):     # registrar hashes + procedencia
        sdir = os.path.join(ROOT, "cdm_spec", f"v{a.cdm_spec}")
        with open(os.path.join(sdir, "SOURCE.txt"), "w", encoding="utf-8") as f:
            f.write(f"Fuente : https://github.com/OHDSI/CommonDataModel (inst/csv), licencia Apache-2.0\n"
                    f"Ref    : {ref}\nFecha  : {dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}\n"
                    f"Vía    : {results[0]['source']} ({results[0]['via']})\n")
            for x, r in zip(assets, results):
                f.write(f"{r['sha256']}  {os.path.basename(x['dest'])}\n")
        names = {x["name"] for x in assets}
        manifest["assets"] = [x for x in manifest["assets"] if x["name"] not in names] + \
                             [{**x, "sha256": r["sha256"]} for x, r in zip(assets, results)]
        save_manifest(manifest)

    bad = [r for r, x in zip(results, assets) if x.get("required") and r["status"] in ("FALTA", "HASH DISTINTO")]
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump({"date": dt.datetime.now(dt.timezone.utc).isoformat(), "network": net.describe(),
                       "results": results}, f, ensure_ascii=False, indent=2)
    if a.json:
        print(json.dumps({"network": net.describe(), "results": results}, ensure_ascii=False, indent=2))
    else:
        d = net.describe()
        print(f"Red: http_proxy={d['http_proxy'] or '-'} https_proxy={d['https_proxy'] or '-'}"
              f"{' (derivado de HTTP_PROXY)' if d['https_proxy_derived_from_http'] else ''} "
              f"no_proxy={len(d['no_proxy'])} entradas, mirrors={len(d['mirrors'])}")
        for r in results:
            print(f"  {r['name']:<22} {r['status']:<28} {r['source'][:72]}  [{r['via']}]")
            for t in r["attempts"]:
                print(f"      ✗ {t['url'][:70]} [{t['via']}] {t['error'][:110]}")
        if any(r["status"].startswith("copia local") for r in results):
            print("AVISO: se usan copias locales como respaldo (no se pudo descargar). Son válidas si el sha256 es OK.")
    if bad:
        print("ERROR: recursos obligatorios no disponibles: " + ", ".join(r["name"] for r in bad), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
