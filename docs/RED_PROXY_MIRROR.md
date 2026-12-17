# Red local con proxy o mirror interno

Esta guía es para equipos que trabajan en una red con proxy corporativo y/o mirrors internos
(Nexus, Artifactory, devpi…) configurados con `HTTP_PROXY`, `http_proxy`, `NO_PROXY` y `no_proxy`.

## Qué accede a la red y qué no

| Componente | ¿Usa red? | Comportamiento |
|---|---|---|
| `tools/fetch_assets.py` (especificación CDM, vocabulario, modelo LLM…) | Sí, lado conectado | **mirror → origen vía proxy → copia local actual**, con verificación de sha256 |
| `tools/fetch_cdm_spec.sh` | Sí | Envoltorio de `fetch_assets.py --cdm-spec` |
| `airgap/make_bundle.sh` | Sí | Ejecuta `fetch_assets.py` y deja `ASSETS_PROVENANCE.json` en el bundle; `pip download` recibe el entorno de proxy normalizado |
| `docker build` (Dockerfile) | Solo la imagen base | La descarga el daemon de Docker, con **su** configuración de proxy; `BASE_IMAGE` puede apuntar a un registro espejo |
| Pipeline NLP (`run_pipeline.py`) | **No** | Guarda air-gap activa: solo se permite loopback. Las variables de proxy no le afectan |
| Extractor LLM (`--llm`) | Solo loopback, o host interno con `allow_non_local` | **Nunca pasa por el proxy** salvo `llm.use_proxy: true` (ver abajo) |
| Job Cloudera (Spark / Hive) | Dentro del clúster | La JVM no usa estas variables y el Metastore está en la red del clúster |

## Variables reconocidas

| Variable | Uso |
|---|---|
| `http_proxy` / `HTTP_PROXY` | Proxy para `http://`. La minúscula tiene prioridad, como en curl y wget |
| `https_proxy` / `HTTPS_PROXY` | Proxy para `https://`. **Si no está definida, se usa la de HTTP** (ver la nota de abajo) |
| `no_proxy` / `NO_PROXY` | Excepciones separadas por comas: `host`, `.sufijo`, `dominio` (incluye sus subdominios), `*`, IP, **CIDR** (`10.0.0.0/8`), `host:puerto` |
| `OMOP_HTTPS_VIA_HTTP_PROXY=0` | Desactiva esa derivación |
| `OMOP_MIRRORS` | Reescrituras de URL a mirrors, en orden de preferencia, separadas por `;`: `origen=mirror` |
| `OMOP_MIRROR_ONLY=1` | No intentar el origen público después de los mirrors |
| `OMOP_CA_BUNDLE` (o `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`) | CA corporativa para proxies con inspección TLS |
| `PIP_INDEX_URL` | Mirror de PyPI. Lo lee pip directamente |

**Por qué se deriva el proxy HTTPS.** Python, curl, git y pip **no** usan `HTTP_PROXY` para URLs
`https://`, y curl ignora además `HTTP_PROXY` en mayúsculas. Con solo `HTTP_PROXY`/`http_proxy`
definidos, todas las descargas HTTPS (GitHub, PyPI, Hugging Face…) intentarían salir directas y
fallarían. `omop_nlp/netconfig.py` usa el proxy HTTP también para HTTPS, y
`fetch_assets.py --print-env` exporta ambas grafías para las herramientas externas.

El **loopback** (`127.0.0.0/8`, `::1`, `localhost`) nunca pasa por el proxy, aunque no figure en `NO_PROXY`.

## Ejemplo de configuración

```bash
export HTTP_PROXY=http://proxy.hospital.local:3128
export http_proxy=$HTTP_PROXY
export NO_PROXY=localhost,127.0.0.1,.hospital.local,10.0.0.0/8
export no_proxy=$NO_PROXY
# Mirrors internos (opcional): GitHub raw y releases vía Nexus
export OMOP_MIRRORS='https://raw.githubusercontent.com/=https://nexus.hospital.local/repository/github-raw/;https://github.com/=https://nexus.hospital.local/repository/github/'
export OMOP_CA_BUNDLE=/etc/pki/ca-trust/source/anchors/hospital-ca.pem
export PIP_INDEX_URL=https://nexus.hospital.local/repository/pypi/simple
```

Si `nexus.hospital.local` está en `NO_PROXY`, los mirrors se consultan directamente; si no, a través del proxy.

## Uso

```bash
python3 tools/fetch_assets.py --check          # diagnóstico: proxies efectivos y alcance de cada URL (no escribe)
python3 tools/fetch_assets.py                  # obtiene o verifica todos los recursos habilitados
python3 tools/fetch_assets.py --only llm_model_gguf   # un recurso deshabilitado, nombrándolo
tools/fetch_cdm_spec.sh 5.5 <commit>           # especificación de otra versión del CDM
bash airgap/make_bundle.sh [ATHENA_DIR] [GGUF] # bundle; incluye ASSETS_PROVENANCE.json
```

Para cada recurso del manifiesto `tools/assets.json` se intenta, en orden:

1. Cada **mirror** de `OMOP_MIRRORS` que reescriba su URL.
2. El **origen**, con el proxy que le corresponda según `NO_PROXY` (se omite con `OMOP_MIRROR_ONLY=1`).
3. La **copia local actual** en `dest`. Se acepta solo si su sha256 coincide con el del manifiesto.

Lo descargado también se valida contra el sha256. Un mirror que sirva un fichero distinto se
descarta y se prueba el siguiente candidato. El script termina con código 1 si falta un recurso
obligatorio o su hash no coincide. Las URL se muestran **sin credenciales** (`http://***@proxy:3128`)
en pantalla y en `ASSETS_PROVENANCE.json`.

**Cuidado con `--print-env`.** Imprime los valores reales, credenciales incluidas, porque se usa con
`eval` dentro de `make_bundle.sh`. No lo redirija a logs.

### Recursos del manifiesto

| Recurso | Estado por defecto | Notas |
|---|---|---|
| `cdm_spec_v5.4_field` / `_table` | Habilitado, obligatorio | Fijado al commit de OHDSI/CommonDataModel; la copia del repositorio sirve de respaldo |
| `athena_vocab` | Deshabilitado | Athena exige cuenta. Suba el zip a su mirror y ponga la URL y el sha256. Se extrae a `vocab_full/` (rechaza rutas fuera del destino); luego `tools/filter_athena.py` |
| `llm_model_gguf`, `llama_server` | Deshabilitados | Rellene la URL de su mirror de modelos o releases y fije el sha256 |

## El LLM y el proxy

El prompt del LLM contiene **texto clínico**. La librería estándar de Python (`urllib`) envía
**cualquier** petición HTTP por `http_proxy` si el host no está en `no_proxy`, también hacia
`127.0.0.1`. Lo comprobamos en este proyecto: antes de la v0.3.0, con `http_proxy` definido y
`no_proxy=localhost`, la llamada a `http://127.0.0.1:8080` **llegaba al proxy con la nota**.

Desde la v0.3.0, `LocalLLM` conecta siempre directamente. Solo usa el proxy con
`"llm": {"use_proxy": true}`, algo que solo tiene sentido con un endpoint interno (`allow_non_local`)
al que únicamente se llegue por proxy, y debe documentarse en el análisis de riesgos. Hay un test
que verifica que el proxy no recibe nada.

## Docker con proxy y registro espejo

- **Daemon** (para descargar la imagen base): configure el proxy en
  `/etc/systemd/system/docker.service.d/http-proxy.conf`. El daemon no lee las variables de su shell.
- **Registro espejo**: `docker build --build-arg BASE_IMAGE=registry.hospital.local/library/python:3.12-slim -f airgap/Dockerfile .`
- La construcción no descarga nada más, porque el proyecto no tiene dependencias de terceros.

## Qué se ha probado

- Con el **proxy real** del entorno de desarrollo, simulando solo `HTTP_PROXY`/`http_proxy`:
  el proxy HTTPS se deriva, la descarga sale por el proxy con la CA indicada y el sha256 coincide
  con la copia del repositorio. `make_bundle.sh` funciona en ese modo y genera `ASSETS_PROVENANCE.json`.
- Con servidores locales (mirror y proxy falsos, 13 tests):
  - mirror antes que origen;
  - descarga a través del proxy;
  - `NO_PROXY` respetado (por sufijo, CIDR y puerto);
  - mirror corrupto descartado;
  - respaldo a la copia local, y error si falta o su hash no coincide;
  - zip con rutas fuera del destino rechazado;
  - el LLM no pasa por el proxy;
  - credenciales ocultas.
- **No se ha probado** con un Nexus o Artifactory real ni con un proxy con autenticación. Python
  envía `user:pass@` del proxy como Basic, pero NTLM o Kerberos en el proxy no están soportados:
  use un proxy local tipo CNTLM.
