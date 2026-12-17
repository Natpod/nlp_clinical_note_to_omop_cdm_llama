# Procedencia del vocabulario de demostración

Generado por `tools/make_demo_vocab.py`. **Es un subconjunto de demostración.** En producción
se usa la descarga de Athena, filtrada con `tools/filter_athena.py`.

## Verificación de identificadores (2026-12-17)

Fuente de referencia: [OHDSI/EunomiaDatasets](https://github.com/OHDSI/EunomiaDatasets), datasets
`GiBleed_5.5` (vocabulario v5.0 18-JAN-19, SNOMED 20180731, RxNorm 20181203) y `Synthea27Nj_5.4`.

**Verificados.** Coinciden `concept_id`, `concept_code` y dominio en los casos siguientes:

| Tipo | Elementos |
|---|---|
| Conceptos (41) | 8507, 8532, 8541, 8554, 8713, 8840, 8876, 9201, 9202, 9203, 9529, 80180, 192671, 201826, 255848, 312437, 313217, 316139, 317009, 320128, 432867, 437663, 586323, 1112807, 1125315, 1154343, 1177480, 1308216, 1341927, 1545958, 3000963, 3004249, 3004410, 3012888, 3016723, 3020891, 3025315, 3027018, 4112853, 4329847, 40762499 |
| `RELATIONSHIP.csv` (8 filas) | Maps to / Mapped from, May treat / May be treated by, Causes / Caused by, Has due to / Due to of |
| `DOMAIN.csv` (8 filas) | Condition 19, Drug 13, Measurement 21, Observation 27, Procedure 10, Visit 8, Metadata 7, Relationship 31 |

**No verificados.** No aparecen en esos datasets; compruébelos en su Athena antes de usarlos:

| Tipo | Elementos |
|---|---|
| Conceptos clínicos | 77670, 255573, 46271022, 1503297, 1307046, 43013024, 956874, 3028437 |
| Contexto y tipo | 4167217 (*Family history of clinical finding*), 4214956 (*History of clinical finding in subject*), 32817 (EHR), 32858 (NLP) |
| Vías de administración | 4132161, 4171047, 4142048, 45956874 |
| Otros usados por el writer | 4182511 (español), 32678 (UTF-8), 756265 (CDM v5.4) |
| Locales | 2000000001 (`LOCAL_ES`): por definición, no existe en Athena |
