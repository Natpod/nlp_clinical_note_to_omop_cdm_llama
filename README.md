# Prototipo: notas clínicas → OMOP CDM v5.4 (local y air-gapped)

Pipeline end-to-end que extrae diagnósticos, fármacos y mediciones de notas clínicas
en **español**, y las **relaciones** entre ellos (indicación, efecto adverso, causa), y los carga
en un **OMOP CDM v5.4** (incluida `FACT_RELATIONSHIP`), sin ninguna llamada de red.

- **Cero dependencias**: solo la biblioteca estándar de Python ≥ 3.10 (SQLite incluido).
  En un entorno aislado eso significa que no hay que pasar paquetes por la frontera.
- **Guarda de red en el proceso**: con `offline_strict` se bloquea cualquier DNS o conexión
  que no sea a loopback (`omop_nlp/offline.py`). Es una defensa extra; el aislamiento
  de verdad lo da la red.
- **LLM local opcional**: un endpoint compatible con OpenAI en `127.0.0.1` (llama.cpp, vLLM, Ollama).
  El LLM solo *propone* menciones. Los `concept_id` siempre salen del vocabulario OMOP local.
- **Trazabilidad**: cada fila clínica derivada enlaza con su mención en `NOTE_NLP` y con la nota original.

> ⚠️ Todos los datos son **sintéticos** y el vocabulario es un **subconjunto de demostración**.
> Antes de usar los `concept_id` de forma real, compruébelos con la versión de Athena que vaya a usar.

## Inicio rápido

```bash
export OMOP_NLP_SALT='una-sal-larga-y-secreta'   # pseudonimización de person_source_value
python3 run_pipeline.py --config config.json
python3 -m unittest discover -s tests            # 52 tests (bloqueo de red, LLM falso, spec, re-derivación, proxy/mirror, relaciones)

# Re-derivar el CDM desde el staging, SIN volver a ejecutar el NLP
# (cambio de versión del CDM o de las reglas de derivación):
python3 run_pipeline.py --from-staging output/staging --cdm-version 5.4
```

Salidas en `output/`:

| Fichero | Contenido |
|---|---|
| `staging/stg_run.csv`, `stg_note.csv`, `stg_mention.csv`, `stg_relation.csv` | **Staging NLP**, independiente de la versión del CDM: notas desidentificadas, una fila por mención con todos sus atributos en columnas y una fila por relación entre menciones |
| `cdm_v54/omop_cdm.sqlite` | Base CDM v5.4: `person`, `observation_period`, `visit_occurrence`, `note`, `note_nlp`, `condition_occurrence`, `drug_exposure`, `measurement`, `observation`, `fact_relationship`, `cdm_source`, `concept`, `relationship`, `domain` + `x_nlp_provenance` |
| `cdm_v54/csv/*.csv` | Exportación por tabla, lista para cargar en PostgreSQL o SQL Server |
| `run_report.json` | Modo, versión del CDM, recuentos, valores truncados, checks de calidad, evaluación P/R/F1 de entidades y de relaciones, y hash SHA-256 del vocabulario |
| `unmapped_terms.csv` | Términos detectados que no están en el vocabulario, para curarlos (p. ej. con Usagi) |

## Arquitectura

```
 notes.csv (export HIS/EHR)
      │
 1. INGESTA ───────────── pseudónimo del paciente (HMAC con la sal)
      │
 2. DESIDENTIFICACIÓN ─── nombres, médicos, NHC, DNI/NIE, teléfono, email → [ETIQUETA]   (deid.py)
      │                    se guarda en NOTE.note_text solo el texto ya desidentificado
 3. PREPROCESO ────────── secciones (Antecedentes, Exploración, Juicio clínico…) y oraciones
      │
 4. NER ───────────────── a) lexicón de CONCEPT + CONCEPT_SYNONYM (coincidencia más larga,
      │                       sin acentos; abreviaturas ≤3 letras distinguen mayúsculas)
      │                    b) reglas: TA 145/90 → sistólica y diastólica; valor y unidad; posología y vía
      │                    c) [opcional] LLM local → anclado al texto y normalizado con el lexicón
      │                    d) candidatos sin mapear ("Omeprazol 20 mg")
 5. CONTEXTO ──────────── NegEx/ConText en español: negación, incertidumbre, familiar,
      │                    antecedente histórico, fármaco suspendido                       (context.py)
 6. NORMALIZACIÓN ─────── concepto fuente → "Maps to" → concepto estándar (p. ej. LOCAL_ES "DM2" → SNOMED 201826)
      │
 6b. RELACIONES ───────── fármaco→diagnóstico (indicación, efecto adverso) y diagnóstico→causa,
      │                    por reglas entre menciones vecinas de la misma frase; [opcional] el LLM
      │                    local propone relaciones SOLO entre menciones ya ancladas    (relations.py)
      │
 7. STAGING ───────────── stg_note + stg_mention + stg_relation: contrato estable (omop_nlp/staging.py),
      │                    independiente de la versión del CDM            ◄── --from-staging empieza aquí
 8. WRITER CDM <versión> ─ person, visit, NOTE_NLP y tablas clínicas según las reglas de abajo
      │                    (omop_nlp/writers/cdm54.py). Cada fila se valida contra la
      │                    ESPECIFICACIÓN OFICIAL de la versión (cdm_spec/v5.4): columnas
      │                    existentes, obligatorias no nulas, varchar(n) truncado y contado
 9. QA ────────────────── checks generados desde la spec (obligatoriedad, FK, dominio de cada
                           *_concept_id) + checks propios + evaluación frente a gold + informe
```

El NLP es la parte cara y la que toca datos sensibles. Por eso se ejecuta **una vez** y deja su
resultado en staging. Cambiar de versión del CDM o de reglas de derivación consiste en añadir o
modificar un writer y re-derivar desde el staging. Un test comprueba que la re-derivación produce
un CDM **byte a byte idéntico**. Ver `docs/VERSIONADO_CDM.md`.

### Reglas de derivación de NOTE_NLP a tablas clínicas

| Dominio | Aserción | Destino |
|---|---|---|
| Condition | presente | `CONDITION_OCCURRENCE` (`condition_type_concept_id = 32858` NLP). Si sale de "Antecedentes personales", `condition_status_source_value='antecedente'` |
| Condition | familiar | `OBSERVATION` 4167217 *Family history of clinical finding*, con `value_as_concept_id` = el diagnóstico |
| Condition | histórico explícito ("en la infancia", "antecedente de") | `OBSERVATION` 4214956 *History of clinical finding in subject* |
| Condition | negado o incierto | **Solo `NOTE_NLP`** (`term_exists='N'`); no se crea ningún registro clínico |
| Drug | presente | `DRUG_EXPOSURE`, con la `sig` literal, `route_concept_id` y `dose_unit_source_value`; "suspender X" → `stop_reason` |
| Measurement | con valor numérico | `MEASUREMENT` con `value_as_number` y `unit_concept_id` (de la nota o la unidad por defecto del concepto) |

Las filas se deduplican por nota (concepto o concepto+valor). Todas las menciones quedan
enlazadas en `x_nlp_provenance` (`cdm_table`, `cdm_row_id`, `note_nlp_id`). En
`NOTE_NLP.term_modifiers` se guardan la aserción, la sección, el método (diccionario, regex o LLM)
y los disparadores, para poder auditar cada decisión.

### Relaciones entre entidades → modelo relacional OMOP

`omop_nlp/relations.py` extrae tres tipos de relación. La orientación es siempre la misma,
aparezcan en el orden que aparezcan en el texto:

| Tipo | Origen → destino | Ejemplos (reglas) | `FACT_RELATIONSHIP` (directa / inversa) |
|---|---|---|---|
| `indication` | fármaco → diagnóstico que trata | «HTA en tratamiento con enalapril» (R1), «paracetamol 1 g cada 8 h para la artrosis» (R2) | *May treat* / *May be treated by* |
| `adverse_effect` | fármaco → problema que provoca | «hemorragia digestiva secundaria a ibuprofeno» (R3), «el ibuprofeno le provocó una hemorragia» (R4) | *Causes* / *Caused by* |
| `due_to` | diagnóstico → diagnóstico causa | «fiebre secundaria a neumonía», «… en el contexto de …» (R5) | *Has due to* / *Due to of* |

Criterios de las reglas (precisión antes que cobertura):

- solo se relacionan menciones **vecinas** de la **misma frase**, mirando el texto que hay entre ellas;
- una coordinación extiende la relación: «en tratamiento con enalapril e ibuprofeno» da dos indicaciones;
- nunca se relaciona una mención **negada**, ni se crea una indicación para un fármaco **suspendido**;
- el LLM local (opcional) recibe la lista numerada de menciones ya detectadas y solo puede elegir
  pares entre ellas. Se descartan índices inexistentes, tipos desconocidos y dominios incoherentes
  (p. ej. un fármaco como causa en `due_to`).

Cómo se materializa en CDM v5.4 (`writers/cdm54.py`):

- `FACT_RELATIONSHIP` enlaza los **hechos clínicos** derivados de las dos menciones
  (`domain_concept_id` 19 Condition, 13 Drug, 21 Measurement o 27 Observation + el `*_id` de la fila),
  en **las dos direcciones**, como hace el propio vocabulario OMOP.
- La relación solo se materializa si **los dos extremos** generaron un hecho. «Paracetamol si
  fiebre» queda en staging y en `NOTE_NLP`, pero la fiebre es hipotética: no hay
  `CONDITION_OCCURRENCE` con la que enlazar. Tampoco se enlazan antecedentes familiares, que son
  hechos de otra persona.
- La mención origen lleva en `NOTE_NLP.term_modifiers` la marca `rel=<tipo>>note_nlp:<id destino>`,
  de modo que la relación también queda trazable a nivel de texto.
- Los `relationship_concept_id` y `domain_concept_id` se leen de `RELATIONSHIP.csv` y `DOMAIN.csv`
  (vienen en toda descarga de Athena). Si faltan, el writer usa identificadores de respaldo verificados
  y el informe lo indica (`relations.vocabulary_source = fallback`).
- QA añade checks específicos: cada `fact_id` existe en la tabla de su dominio, ambos hechos son de la
  misma persona, no hay duplicados ni autorrelaciones, el `relationship_concept_id` está en
  `RELATIONSHIP` y cada fila tiene su inversa.

Consulta de ejemplo (sirve igual sobre las vistas de Hive o Impala en Cloudera):

```sql
SELECT d.drug_source_value, r.relationship_name, c.condition_source_value
FROM fact_relationship f
JOIN relationship r          ON r.relationship_concept_id = f.relationship_concept_id
JOIN drug_exposure d         ON f.domain_concept_id_1 = 13 AND d.drug_exposure_id = f.fact_id_1
JOIN condition_occurrence c  ON f.domain_concept_id_2 = 19 AND c.condition_occurrence_id = f.fact_id_2;
```

Otras estructuras relacionales del CDM v5.4 que este prototipo **no** rellena todavía:
`*_event_id` + `*_event_field_concept_id` en `MEASUREMENT`/`OBSERVATION` (p. ej. un valor que
modifica un diagnóstico) y `EPISODE`/`EPISODE_EVENT` (episodios de enfermedad o líneas de tratamiento,
pensados sobre todo para oncología). Encajarían como reglas nuevas del writer sobre el mismo
`stg_relation`, sin repetir el NLP.

## Resultados sobre los datos de demostración

6 notas sintéticas, 77 anotaciones gold de entidades y 7 de relaciones (`data/gold_relations.csv`):

- 113/113 checks de calidad en PASS (la mayoría generados desde la especificación v5.4).
- Entidades: P = R = F1 = 1,00. Relaciones: P = R = F1 = 1,00 (6 materializadas en
  `FACT_RELATIONSHIP` como 12 filas; la séptima tiene un extremo hipotético).

**Esta cifra no es representativa**: las reglas se ajustaron sobre esas mismas notas.
La evaluación sí cazó un error real durante el desarrollo: el separador de oraciones
no cortaba en "DM2.", y la negación de "No HTA ni DM2" se propagaba a "Asma en la infancia".
Para conocer el rendimiento real hay que anotar un conjunto propio, separado y ciego
(ver "Camino a producción").

Al validar contra la especificación oficial aparecieron dos errores reales más:

- el `stop_reason` que escribía el writer superaba el `varchar(20)` de la spec;
- el nombre de columna `"offset"` viene entrecomillado en la spec por ser palabra reservada.

Ambos están corregidos.

## Despliegue en el entorno air-gapped

```
 LADO CONECTADO                              FRONTERA                LADO AISLADO
 ────────────────                            ────────                ────────────
 Athena: descargar SNOMED, RxNorm(+Ext),   ┐
   LOINC, UCUM, ICD10/CIE-10-ES…            │  bundle .tar.gz         sha256sum -c
 (opcional) llama-server + modelo GGUF      ├─ + SHA256SUMS  ──────►  install_offline.sh
 (opcional) wheels / imagen Docker          │  (soporte aprobado,     tests + pipeline
 airgap/make_bundle.sh ATHENA_DIR [GGUF]    ┘   registro del hash)    docker run --network none
```

1. **Conectado**: `bash airgap/make_bundle.sh /ruta/athena [/ruta/modelo.gguf]`. Genera
   `dist/omop-nlp-airgap-<ver>.tar.gz` con su `SHA256SUMS` y el hash global, que hay que
   anotar en el registro de transferencia.
2. **Transferencia** por el canal aprobado (soporte cifrado, diodo de datos…). Antes de
   entrar, pasar el antivirus o escáner que exija la organización.
3. **Aislado**: `tar xzf …; cd omop-nlp-airgap-<ver>; OMOP_NLP_SALT=… bash airgap/install_offline.sh`.
   El script verifica la integridad, ejecuta los tests (incluido el de bloqueo de red) y lanza una ejecución de prueba.
4. **Datos reales**: cambiar `paths.notes` en `config.json` al export del HIS
   (columnas: `note_source_id, person_source_value, gender, year_of_birth, visit_type, note_date, note_title, note_text`).
5. **Con Docker**: ver `airgap/Dockerfile` (`docker save` / `docker load`, `--network none`).
6. **LLM local**: ver `airgap/llm_local.md`.
7. **Cloudera (CML / CDP)** sin registro Docker: ver `cloudera/README_CLOUDERA.md`.
8. **Cambios de versión del CDM**: ver `docs/VERSIONADO_CDM.md`.
9. **Red local con proxy o mirror interno** (`HTTP_PROXY`, `NO_PROXY`…): ver `docs/RED_PROXY_MIRROR.md`.
   `make_bundle.sh` obtiene la especificación y demás recursos vía mirror o proxy, y si no hay acceso
   usa las copias del repositorio verificadas por sha256.

Con el vocabulario completo de Athena, el loader lee en streaming y filtra por
`vocabulary.vocabularies` y `vocabulary.synonym_languages` (4182511 = español, 4180186 = inglés).
Los sinónimos en español de SNOMED/LOINC son escasos en Athena. Lo recomendable es mantener un
vocabulario local (`LOCAL_ES`, `concept_id` > 2 000 000 000, con relación `Maps to`) con las
abreviaturas y expresiones propias del hospital. `unmapped_terms.csv` sirve para alimentarlo.

## Estructura

```
omop_nlp/
  textutil.py   normalización con offsets estables y segmentación en oraciones
  vocab.py      loader Athena (TSV) y lexicón
  deid.py       desidentificación por reglas y pseudónimos HMAC
  sections.py   secciones de informes españoles
  ner.py        diccionario, presión arterial, valores y unidades, posología, candidatos sin mapear
  context.py    negación, incertidumbre, familiar, histórico, suspendido
  relations.py  relaciones entre menciones (reglas en español + LLM local opcional)
  llm.py        extractor LLM local opcional (stdlib urllib) con anclaje y normalización
  offline.py    guarda de red en el proceso
  netconfig.py  proxy/NO_PROXY/mirrors/CA corporativa (y el LLM nunca por proxy)
  staging.py    contrato del staging NLP (STAGING_VERSION)
  cdm_spec.py   lector de la especificación oficial: DDL, tipos Spark, validación de filas
  writers/      un writer por versión del CDM (cdm54.py) + materialización validada
  pipeline.py   orquestación: extract() → staging → writer → QA
  qa.py         checks (generados desde la spec + propios), evaluación P/R/F1, exportación CSV
cdm_spec/v5.4/  especificación oficial OHDSI (Field/Table Level CSV, Apache-2.0) + SOURCE.txt con commit y hashes
docs/           VERSIONADO_CDM.md, RED_PROXY_MIRROR.md
tools/          vocabulario demo, notas sintéticas, filter_athena.py, fetch_assets.py + assets.json, fetch_cdm_spec.sh
airgap/         make_bundle.sh, install_offline.sh, Dockerfile, llm_local.md
cloudera/       job CML / edge node: Hive → NLP → tablas CDM en Hive (ver cloudera/README_CLOUDERA.md)
tests/          52 tests unitarios y end-to-end
```

## Limitaciones y camino a producción

| Área | Prototipo | Producción recomendada |
|---|---|---|
| Base CDM | SQLite (local) o Hive (Cloudera), solo las tablas que se rellenan; DDL generado desde la spec oficial | PostgreSQL o Hive/Iceberg con todas las tablas del CDM; vocabulario completo cargado |
| Desidentificación | Regex | Regex + NER de PHI entrenado en local + revisión humana por muestreo; evaluar la fuga residual |
| NER | Diccionario + reglas | Añadir un modelo clínico en español (transformer local o MedCAT) y/o el LLM local; conservar la normalización por vocabulario |
| Contexto | NegEx/ConText con reglas | Ampliar disparadores con un corpus propio y validar sobre notas reales |
| Relaciones | 3 tipos, reglas entre menciones vecinas de una frase | Más tipos (dosis↔fármaco, resultado↔diagnóstico vía `*_event_id`, `EPISODE`), relaciones entre frases y un modelo de extracción de relaciones evaluado sobre notas anotadas |
| Fechas | Fecha de la nota | Expresiones temporales ("hace 3 meses") → fecha del evento; `*_end_date` reales |
| Evaluación | 5 notas propias | ≥ 200 notas anotadas por clínicos (doble anotación, kappa); P/R/F1 por dominio y aserción |
| Calidad | Checks mínimos | OHDSI DataQualityDashboard y Achilles. Son paquetes R: preparar un repositorio CRAN/GitHub local o una imagen Docker con todo preinstalado |
| Mapeo | Lexicón | Usagi (offline) para curar `unmapped_terms.csv` hacia `LOCAL_ES` |
| Operación | CLI | Orquestador (cron/Airflow interno), cargas incrementales por `note_id`, logs sin PHI, versionado del vocabulario por hash |
