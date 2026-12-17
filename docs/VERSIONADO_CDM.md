# Gestión de cambios de versión del OMOP CDM

> **Estado (desde v0.2.0):** los pasos 1 a 3 de la [hoja de ruta](#7-hoja-de-ruta-de-implementación) están
> implementados y el 4 lo está en su forma básica. El prototipo escribe **CDM v5.4**; añadir una
> versión consiste en añadir su especificación y su writer (ver *Cómo añadir una versión del CDM*, al final).

## Principio: regenerar, no migrar

La extracción NLP es **reproducible**: con las mismas notas, el mismo vocabulario y la misma
versión del código se obtiene el mismo resultado. Ante una versión nueva del CDM:

1. se **vuelve a derivar** el CDM nuevo en paralelo, sin tocar el actual;
2. se valida;
3. se cambia el consumo de uno a otro con una operación reversible.

Modificar las tablas en producción con `ALTER TABLE` es más arriesgado y más difícil de deshacer.
Los scripts de migración oficiales de OHDSI siguen siendo útiles como referencia de qué cambia
entre versiones, sobre todo para las tablas que **no** vienen del NLP.

---

## 1. Separar la extracción del formato CDM

```
notas ──► NLP ──► STAGING NLP (independiente de la versión) ──► writer CDM v5.4 ──► omop_cdm_v54.*
                                                           └──► writer CDM v5.x ──► omop_cdm_v5x.*
```

- **Capa de staging (`stg_mention`, junto con `stg_note` y `stg_run`)**, en `omop_nlp/staging.py`.
  Casi nunca cambia; si lo hace de forma incompatible, sube `STAGING_VERSION`. Una fila por mención, con columnas reales:
  `note_source_id`, `offset_start`, `offset_end`, `lexical_variant`, `source_concept_id`,
  `concept_id`, `domain_id`, `assertion`, `negated`, `subject`, `certainty`, `temporal`,
  `section`, `method`, `value_as_number`, `unit_concept_id`, `unit_source_value`, `sig`,
  `route_concept_id`, `dose_unit_source_value`, `drug_status`, `nlp_system`, `run_id`.
  Hoy parte de esta información solo existe dentro del texto de `NOTE_NLP.term_modifiers`, y
  convertirla en columnas es requisito para todo lo demás.
- **`stg_relation`** (staging v2, desde la v0.4.0): una fila por relación entre menciones
  (`relation_type`, `mention_id_1` origen, `mention_id_2` destino, `trigger`, `method`). El writer
  de cada versión decide cómo materializarla; en v5.4, `FACT_RELATIONSHIP`. Un staging v1 (sin
  relaciones) se sigue leyendo: `stg_relation` se trata como vacía.
- **Writers por versión** (`omop_nlp/writers/cdm54.py`, registrados en `omop_nlp/writers/__init__.py`): leen el staging y aplican las reglas
  de enrutado (Condition → `CONDITION_OCCURRENCE`, familiar → `OBSERVATION`…) con las columnas
  de esa versión.

Con esta separación, un cambio de CDM consiste en añadir un writer: **no hay que volver a ejecutar el NLP**.

## 2. Generar el DDL desde la especificación oficial

El repositorio [OHDSI/CommonDataModel](https://github.com/OHDSI/CommonDataModel) publica, para cada versión:

- la especificación de campos en CSV (tabla, campo, tipo, si es obligatorio, FK al dominio…);
- el DDL oficial para cada SGBD, incluidos Spark e Impala;
- los scripts de migración entre versiones (p. ej. 5.3 → 5.4).

Recomendación:

1. En el lado conectado, descargar estos ficheros para la versión objetivo e incluirlos en el bundle,
   bajo `cdm_spec/v5.4/`.
2. Generar con la especificación los esquemas de SQLite y Spark. Ya está hecho en `omop_nlp/cdm_spec.py`
   y `cloudera/spark_io.py:cdm_schemas()`; la especificación v5.4 está en `cdm_spec/v5.4/`, con
   `SOURCE.txt` (commit y hashes), y se descarga con `tools/fetch_cdm_spec.sh`.
3. Añadir un test por writer que compruebe que:
   - todas las columnas **obligatorias** de la versión se rellenan;
   - todo `*_concept_id` pertenece al dominio que indica la especificación;
   - no se escriben columnas que no existan en esa versión.

## 3. En Cloudera: una base de datos por versión y vistas estables

```
omop_cdm_staging        ← staging NLP, independiente de la versión del CDM
omop_vocab_20261201     ← vocabulario (versionado por fecha o hash de Athena, no por versión del CDM)
omop_cdm_v54_a / _b     ← tablas físicas v5.4, dos huecos (blue/green): cada carga escribe en el NO publicado
omop_cdm_v55_a / _b     ← tablas físicas de una versión nueva en validación
omop_cdm                ← SOLO VISTAS → hueco publicado + vocabulario (Impala, Atlas e informes leen de aquí)
```

Los **dos huecos por versión** salieron de las pruebas. Con una sola base por versión, recargar
la misma versión (re-derivar o repetir la carga nocturna) sobrescribía la base que estaban leyendo
los consumidores, aunque luego no se publicara.

`cloudera/cml_job.py` hace todo esto: `--publish` (solo si todos los checks pasan) y
`--point-to <base>` (vuelta atrás). Las comprobaciones de abajo están automatizadas allí; el SQL
se incluye para entender qué hace, o para ejecutarlo a mano en Impala.

Creación inicial de las vistas (Hive/Impala):

```sql
CREATE DATABASE IF NOT EXISTS omop_cdm;
CREATE VIEW omop_cdm.person               AS SELECT * FROM omop_cdm_v54.person;
CREATE VIEW omop_cdm.condition_occurrence AS SELECT * FROM omop_cdm_v54.condition_occurrence;
-- … una por tabla CDM; las de vocabulario apuntan a omop_vocab_<versión>
CREATE VIEW omop_cdm.concept              AS SELECT * FROM omop_vocab_20261201.concept;
```

Paso a producción y vuelta atrás:

```sql
ALTER VIEW omop_cdm.person AS SELECT * FROM omop_cdm_v55.person;   -- paso a producción
ALTER VIEW omop_cdm.person AS SELECT * FROM omop_cdm_v54.person;   -- vuelta atrás
```

Notas:

- El cambio **no es atómico entre tablas**. Ejecute todos los `ALTER VIEW` en un único script
  dentro de una ventana de mantenimiento y después `INVALIDATE METADATA` en Impala.
- Si la versión nueva **añade o quita columnas**, `SELECT *` cambia lo que ven los consumidores.
  Esto es exactamente lo que hay que comunicar en el changelog (sección 6).
- Conserve la versión anterior **al menos un ciclo completo de carga** antes de borrarla.
- El vocabulario evoluciona mucho más a menudo que el CDM: conceptos que se deprecan y mapeos
  que cambian. Gestiónelo con el mismo patrón y vuelva a mapear desde `source_concept_id`,
  que es estable porque procede de las notas.

## 4. Validar antes del cambio

| Comprobación | Cómo | Criterio |
|---|---|---|
| Calidad estructural | Checks de `omop_nlp/qa.py` y, en producción, **DataQualityDashboard** sobre la versión nueva | Sin fallos nuevos frente a la versión vigente |
| Volumen por tabla | Comparar `COUNT(*)` por tabla entre ambas bases | Toda diferencia explicada en el changelog |
| Distribución de conceptos | Diff por `concept_id` (consulta de abajo) | Sin pérdidas ni altas inesperadas |
| Rendimiento NLP | Evaluación contra el gold (`run_report.json → evaluation`) | **Idéntica**: el NLP no ha cambiado |
| Herramientas | Ejecutar Achilles y abrir Atlas contra la versión nueva | Sin errores |

Diff por concepto (ejemplo para `condition_occurrence`; repetir por tabla clínica):

```sql
SELECT COALESCE(a.c, b.c) AS concept_id, a.n AS n_vigente, b.n AS n_nueva
FROM      (SELECT condition_concept_id c, COUNT(*) n FROM omop_cdm_v54.condition_occurrence GROUP BY 1) a
FULL JOIN (SELECT condition_concept_id c, COUNT(*) n FROM omop_cdm_v55.condition_occurrence GROUP BY 1) b
       ON a.c = b.c
WHERE a.n IS NULL OR b.n IS NULL OR a.n <> b.n
ORDER BY 1;
```

## 5. Comprobar la compatibilidad de las herramientas antes de migrar

Atlas/WebAPI, Achilles y DataQualityDashboard soportan versiones concretas del CDM. A fecha de
este documento, la versión de referencia de OHDSI es la **v5.4**. La v6.0 no está soportada por
el ecosistema de herramientas y OHDSI no la recomienda para producción.

**No migre a una versión del CDM hasta que las herramientas que usa la soporten.**

En el entorno air-gapped, transfiera en el **mismo bundle** y en versiones que se sepa compatibles:
la especificación y el DDL del CDM, el vocabulario, el código del ETL, y Achilles/DQD con sus
dependencias de R.

## 6. Trazabilidad de cada carga

Cada base `omop_cdm_vXX` debe poder reproducirse y auditarse:

- **`cdm_source`**, en cada carga:
  - `cdm_version` (p. ej. `v5.4`);
  - `cdm_version_concept_id`. El prototipo usa `756265` para la v5.4: **verifíquelo en su Athena**;
  - `vocabulary_version`, que en el prototipo son los primeros caracteres del SHA-256 del vocabulario;
  - `cdm_etl_reference`, con la versión del código: tag o hash de Git, o el hash del bundle.
- **`run_report.json`**: archívelo por carga. Ya incluye el hash del vocabulario, los conteos,
  los checks de calidad y la evaluación.
- **Changelog del ETL** con versionado semántico:

  | Cambio | Versión |
  |---|---|
  | Writer para una nueva versión del CDM | *minor* |
  | Reglas de derivación que cambian resultados | *minor*, con nota de impacto |
  | Correcciones sin cambio de resultados | *patch* |
  | Cambios incompatibles en el staging | *major* |

## 7. Hoja de ruta de implementación

| # | Paso | Estado en el prototipo |
|---|---|---|
| 1 | Staging (`stg_run`, `stg_note`, `stg_mention`) con columnas reales y writer `cdm54` separado; `--from-staging` | ✅ Hecho. Un test comprueba que la re-derivación da un CDM byte a byte idéntico |
| 2 | Especificación oficial en el bundle; DDL, tipos Spark, validación de filas y checks generados desde ella | ✅ Hecho. Ha detectado dos errores reales: `stop_reason` > `varchar(20)` y la columna `"offset"` entrecomillada |
| 3 | `cml_job.py` escribe en `omop_cdm_v54_a`/`_b` y publica las vistas `omop_cdm` solo si los checks pasan; `--point-to` para volver atrás | ✅ Hecho. Probado con Spark local y metastore Hive embebido; **no en un clúster real** |
| 4 | Vocabulario en base propia `omop_vocab_<versión>` | ✅ Básico: `--vocab-db`, y las vistas de vocabulario se conservan al cambiar de hueco |
| 5 | Script de validación de la sección 4 (conteos y diff por concepto) | Pendiente |
| 6 | `cdm_source.cdm_etl_reference` relleno automáticamente | ✅ Hecho: versión del ETL, versión del staging y `run_id` |

Orden recomendado: **1 → 2 → 3 → 4 → 5 → 6**. Los pasos 1 a 3 permiten añadir una versión del CDM
sin volver a ejecutar el NLP ni afectar a los consumidores.

## Checklist para un cambio de versión

- [ ] Las herramientas que usamos (Atlas, Achilles, DQD) soportan la nueva versión.
- [ ] La especificación y el DDL oficiales de la nueva versión están descargados, en el bundle y verificados por hash.
- [ ] Hay un writer para la versión nueva y sus tests pasan.
- [ ] Se ha cargado `omop_cdm_vNEW` en paralelo a partir del staging, sin tocar la versión vigente.
- [ ] DQD, el diff de conteos y conceptos y la evaluación contra el gold están revisados y documentados.
- [ ] El changelog y la comunicación a los consumidores incluyen las columnas nuevas o eliminadas.
- [ ] Se han cambiado las vistas `omop_cdm` en la ventana de mantenimiento y se ha ejecutado `INVALIDATE METADATA`.
- [ ] Se conserva `omop_cdm_vOLD` durante al menos un ciclo de carga y hay un plan de vuelta atrás probado.

## Cómo añadir una versión del CDM (p. ej. 5.5)

1. **Lado conectado:** ejecutar `tools/fetch_cdm_spec.sh 5.5 <commit>`, que crea `cdm_spec/v5.5/` con su `SOURCE.txt`.
2. Copiar `omop_nlp/writers/cdm54.py` a `cdm55.py`. Ajustar `CDM_VERSION`, `CDM_VERSION_CONCEPT_ID`,
   `TABLES` y las columnas que hayan cambiado. Registrarlo en `WRITERS` en `omop_nlp/writers/__init__.py`.
3. Pasar los tests. `test_writer_tables_exist_in_spec` y la validación de filas avisan de las columnas
   que ya no existen y de las obligatorias nuevas.
4. Re-derivar sin NLP: `cml_job.py --from-staging-db omop_cdm_staging --cdm-version 5.5 --target-db omop_cdm`.
   El resultado queda en `omop_cdm_v55_a`, sin publicar.
5. Validar (sección 4) y publicar con `--point-to omop_cdm_v55_a --target-db omop_cdm` en la ventana de mantenimiento.
