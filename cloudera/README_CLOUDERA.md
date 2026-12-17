# Despliegue en Cloudera (CML / Cloudera AI) sin registro Docker

**No hace falta un registro Docker.** El pipeline solo usa la biblioteca estándar de Python,
así que corre tal cual en un **ML Runtime estándar** de los que ya trae la instalación de CML.
En Private Cloud, esas imágenes se cargan en el registro interno del clúster durante la
instalación; usted no tiene que gestionar ninguno. El Dockerfile de `airgap/` es opcional y aquí no se usa.

```
 HIS ──► Hive/Impala (his.notas)                                     Impala / Hue / Atlas
              │  Spark (driver CML)                                         ▲
              ▼                                                             │
     CSV en disco local del pod ──► NLP (subproceso, red bloqueada) ──► staging + CSV CDM ──► Spark ──► omop_cdm_v54_a|b ◄── vistas omop_cdm
```

El NLP se ejecuta en un subproceso con la guarda de red activa. Spark solo mueve
datos dentro del clúster: lee las notas y escribe las tablas CDM.

## 1. Subir el código al proyecto

Elija una vía:

- **Git interno** (GitLab o Bitbucket on-prem): *New Project → Git → URL interna*.
- **Sin Git**: *New Project → Blank*. Después, en *Files → Upload*, suba `omop-nlp-airgap-0.4.0.tar.gz`
  y descomprímalo desde una sesión (*Terminal Access*):
  ```bash
  cd /home/cdsw
  sha256sum omop-nlp-airgap-0.4.0.tar.gz            # compárelo con el hash del registro de transferencia
  tar xzf omop-nlp-airgap-0.4.0.tar.gz --strip-components=1
  sha256sum --quiet -c SHA256SUMS && python3 -m unittest discover -s tests
  ```

**Red con proxy o mirror.** La obtención de recursos (especificación CDM, vocabulario,
modelo LLM) se hace en el lado conectado con `tools/fetch_assets.py`, que respeta `HTTP_PROXY`,
`NO_PROXY` y `OMOP_MIRRORS` y, si no hay acceso, usa las copias del repositorio (ver
`docs/RED_PROXY_MIRROR.md`). Los Jobs de CML no necesitan salir a la red: aunque el workspace
defina variables de proxy, el NLP se ejecuta con la guarda air-gap y el LLM nunca usa el proxy.

**Vocabulario.** No suba la descarga completa de Athena, que pesa varios GB y no cabe bien
en la RAM de un pod. En el lado conectado, redúzcala antes de crear el bundle:
```bash
python3 tools/filter_athena.py /ruta/athena_completo /ruta/athena_filtrado
bash airgap/make_bundle.sh /ruta/athena_filtrado
```
Si aun así es grande, déjela en HDFS u Ozone y añada al inicio del job:
```bash
hdfs dfs -get -f /datos/omop/vocab_filtrado/* vocab/
```

## 2. Configurar el proyecto

| Dónde | Qué |
|---|---|
| *Project Settings → Advanced → Environment Variables* | `OMOP_NLP_SALT` = sal larga y secreta. Si se pierde o cambia, cambian los `person_source_value` |
| *Collaborators* | Acceso restringido: el proyecto lee notas con datos personales |
| `cloudera/config.cloudera.json` | Vocabularios, LLM y nombre del `cdm_source` |
| Runtime | **Python ≥ 3.10**, Workbench o JupyterLab, edición *Standard*, con el **Spark Runtime Addon** activado si se usa Hive |
| Recursos | 2 vCPU / 8 GB con el vocabulario filtrado; suba a 16 GB si incluye RxNorm Extension completo |

## 3. Bases de datos y Jobs

### Disposición en Hive (con `--target-db omop_cdm`)

```
omop_cdm_staging        staging NLP (stg_run, stg_note, stg_mention, stg_relation): independiente de la versión del CDM
omop_cdm_v54_a          ┐ tablas CDM v5.4 físicas, dos huecos (blue/green). Cada carga escribe en el
omop_cdm_v54_b          ┘ hueco NO publicado: nunca toca lo que están leyendo los consumidores
omop_vocab_20261201     vocabulario Athena (--vocab-db): concept, concept_relationship, concept_synonym,
                        relationship y domain. Versionado por fecha o hash, no por versión del CDM
omop_cdm                SÓLO VISTAS → hueco publicado + vocabulario. Impala, Atlas e informes leen de aquí.
                        Las propiedades omop.points_to y omop.vocab_points_to dicen a qué apuntan.
```

- `fact_relationship` (relaciones entre entidades: indicación, efecto adverso, causa) se carga y se
  publica como el resto de tablas, sin opciones nuevas. Para leer el tipo de relación por nombre, únala
  con la vista `omop_cdm.relationship`; si el vocabulario cargado no trae `RELATIONSHIP.csv`, vuelva
  a ejecutar el Job A con una descarga de Athena (que siempre la incluye).
- **Publicar** (`--publish`) consiste en recrear las vistas de `omop_cdm` para que apunten al hueco recién cargado.
  **Solo se publica si pasan todos los checks de calidad.** Si alguno falla, lo cargado queda en el
  hueco no publicado para revisarlo, y los consumidores no notan nada.
- Si `omop_cdm` contiene **tablas reales**, el job se niega a publicar y lo comprueba **antes** de ejecutar el NLP.
  Esto pasa, por ejemplo, con una carga de la v0.1. Renómbrela o muévala antes de publicar.
- Cada publicación deja `output/publish_views_impala.sql`, con el SQL equivalente para Impala.
  Impala no tiene `CREATE OR REPLACE VIEW`, así que el fichero usa `DROP` + `CREATE`.

### Jobs (*Jobs → New Job*, Script: `cloudera/cml_job.py`)

**Job A, vocabulario.** Se ejecuta manualmente, una vez por cada versión de Athena.
```
--notes data/notes.csv --target-db omop_cdm --vocab-db omop_vocab_20261201 --load-vocab --keep-output ""
```
Con el vocabulario en HDFS, use `--load-vocab hdfs:///datos/omop/vocab_filtrado`.

**Job B, extracción NLP → staging → CDM, publicando.** Se programa (p. ej. cada noche).
```
--source-table his.notas_clinicas
--mapping {"note_source_id":"id_nota","person_source_value":"nhc","gender":"sexo","year_of_birth":"anio_nac","visit_type":"tipo_visita","note_date":"fecha","note_title":"titulo","note_text":"texto"}
--where "fecha >= '2026-01-01'"
--target-db omop_cdm --vocab-db omop_vocab_20261201 --publish --format parquet
```

**Job C, re-derivación SIN NLP.** Para un cambio de versión del CDM o de las reglas de derivación.
```
--from-staging-db omop_cdm_staging --cdm-version 5.4 --target-db omop_cdm
```
Sin `--publish`, deja el resultado en el hueco no publicado para validarlo con DQD y comparar
con lo publicado (`docs/VERSIONADO_CDM.md`, sección 4). Cuando esté validado, publíquelo con el Job D.

**Job D, publicar o volver atrás a mano.** Solo mueve las vistas; no procesa nada.
```
--point-to omop_cdm_v54_a --target-db omop_cdm
```

Notas sobre los argumentos:

- `--source-table` también acepta una consulta: `"SELECT ... FROM his.notas n JOIN his.episodios e ..."`.
  `--mapping` traduce sus columnas a las que espera el pipeline.
- `gender` debe valer `M`/`F` y `visit_type` debe valer `OP`/`IP`/`ER`. Si su HIS usa otros códigos,
  tradúzcalos en el propio mapping, p. ej. `"visit_type":"CASE ambito WHEN 'URG' THEN 'ER' WHEN 'HOSP' THEN 'IP' ELSE 'OP' END"`.
- Con Iceberg configurado en el clúster, use `--format iceberg`. Si no, `parquet`.
- `--db-location /ruta/base` crea las bases nuevas en `/ruta/base/<base>.db` (HDFS, Ozone o S3).

Salidas:

- Las bases de arriba.
- En el proyecto (`output/`): `run_report.json`, `unmapped_terms.csv`, el staging, los CSV del CDM
  y `publish_views_impala.sql`. Puede revisarlos sin acceso a Hive.
- El job termina con código 1 si algún check de calidad falla, así que el Job aparece en rojo.
  En ese caso no se publica nada.

Tras publicar, refresque Impala:
```sql
INVALIDATE METADATA omop_cdm.measurement;   -- o simplemente: INVALIDATE METADATA;
```

## 4. Prueba sin Hive (modo demo)

```bash
OMOP_NLP_SALT=prueba python3 cloudera/cml_job.py --notes data/notes.csv
```
Deja `output/staging/`, `output/cdm_v54/omop_cdm.sqlite`, los CSV y el informe en el proyecto. No usa Spark.

## 5. Sin CML (solo CDP Base, edge node)

Lo mismo con el Python 3 del nodo y `spark3-submit` (o `spark-submit`):
```bash
export OMOP_NLP_SALT=...
spark3-submit --master yarn --deploy-mode client cloudera/cml_job.py --source-table ... --target-db omop_cdm
```
Use **deploy-mode client**: el NLP corre en el driver y lee el código y el vocabulario del disco local.
En un clúster kerberizado, haga antes `kinit` con un keytab de servicio.

## 6. Dependencias Python adicionales (si algún día hacen falta)

Sin registro Docker y sin PyPI: descargue las wheels en el lado conectado
(`airgap/requirements-optional.txt`; ajuste `--platform` y `--python-version` al runtime),
súbalas en `wheelhouse/` e instálelas en una sesión:
```bash
pip3 install --no-index --find-links wheelhouse -r airgap/requirements-optional.txt
```
Quedan instaladas en `/home/cdsw/.local`, persistente por proyecto, y las ven también los Jobs.

## 7. LLM local en Cloudera (opcional)

- **Dentro del propio Job**: suba `llama-server` y el `.gguf` al proyecto o a HDFS, arránquelo en
  `127.0.0.1` al inicio del job y pase `--llm`. Necesita CPU/RAM suficientes, o un perfil con GPU.
- **Como CML Application** o con **Cloudera AI Inference**: el endpoint ya no es loopback.
  Ponga `"allow_non_local": true` y la URL interna en `config.cloudera.json`. El tráfico
  no sale del clúster, pero debe quedar documentado en el análisis de riesgos.

## Qué se ha probado y qué no

Con **Spark 3.5 en modo local y metastore Hive embebido** se han probado estos escenarios:

| Escenario | Resultado |
|---|---|
| Base lógica con una tabla real | Falla **antes** del NLP |
| Carga completa: extracción con `--mapping`, NLP, staging, CDM en `_v54_a`, vocabulario en su base, publicación | Los consumidores ven los datos a través de las vistas (JOIN `measurement`–`concept`) |
| Re-derivación desde `omop_cdm_staging` con `--publish` | Se carga y publica `_v54_b` |
| Check de calidad en FAIL provocado (vocabulario sin mmHg) | Se carga en `_v54_a`, **no se publica**, las vistas siguen en `_v54_b` |
| `--point-to omop_cdm_v54_a` | Vuelta atrás correcta; las vistas de vocabulario se conservan |
| v0.4.0: carga con relaciones y re-derivación desde staging | `fact_relationship` (12 filas) en `_v54_a` y `_v54_b`; `stg_relation` en staging; `relationship` y `domain` en la base de vocabulario; JOIN `fact_relationship`–`relationship`–`drug_exposure`–`condition_occurrence` a través de las vistas |

También se han probado el modo sin Spark (`--notes`), los tests unitarios y el bundle.

❌ **No se ha probado en un CML o CDP real**: ni el Spark Runtime Addon, ni YARN o Kerberos, ni
`--format iceberg`, ni Impala leyendo las vistas creadas por Spark. Si Impala no pudiera leerlas,
ejecute en `impala-shell` o Hue el `publish_views_impala.sql` generado. Haga una primera ejecución
con `--limit 100` y revise el informe.
