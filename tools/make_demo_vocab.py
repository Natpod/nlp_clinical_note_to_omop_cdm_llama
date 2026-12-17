"""Genera un subconjunto DEMO de vocabulario en formato Athena (TSV).

En producción NO se usa este script: se descarga el vocabulario completo de
https://athena.ohdsi.org en una máquina con red y se transfiere al entorno
air-gapped (ver airgap/README_AIRGAP.md). Los concept_id de aquí son los
estándar de OMOP, pero deben validarse contra la versión de Athena que se use.
"""
import csv, os, sys

ES = 4182511  # Spanish language
EN = 4180186  # English language
rows = [
 # concept_id, name, domain, vocabulary, class, standard, code, [sinónimos ES]
 (201826, "Type 2 diabetes mellitus", "Condition", "SNOMED", "Clinical Finding", "S", "44054006",
  ["diabetes mellitus tipo 2", "diabetes tipo 2", "DM tipo 2", "diabetes mellitus tipo II"]),
 (2000000001, "DM2 (abreviatura local)", "Condition", "LOCAL_ES", "Abreviatura", "", "DM2", ["DM2"]),
 (320128, "Essential hypertension", "Condition", "SNOMED", "Clinical Finding", "S", "59621000",
  ["hipertensión arterial", "hipertensión esencial", "HTA", "hipertensión arterial esencial"]),
 (432867, "Hyperlipidemia", "Condition", "SNOMED", "Clinical Finding", "S", "55822004",
  ["dislipemia", "dislipidemia", "hiperlipidemia"]),
 (4329847, "Myocardial infarction", "Condition", "SNOMED", "Clinical Finding", "S", "22298006",
  ["infarto agudo de miocardio", "infarto de miocardio", "IAM"]),
 (4112853, "Malignant tumor of breast", "Condition", "SNOMED", "Clinical Finding", "S", "254837009",
  ["cáncer de mama", "carcinoma de mama", "neoplasia maligna de mama"]),
 (255573, "Chronic obstructive lung disease", "Condition", "SNOMED", "Clinical Finding", "S", "13645005",
  ["EPOC", "enfermedad pulmonar obstructiva crónica"]),
 (313217, "Atrial fibrillation", "Condition", "SNOMED", "Clinical Finding", "S", "49436004",
  ["fibrilación auricular", "FA"]),
 (316139, "Heart failure", "Condition", "SNOMED", "Clinical Finding", "S", "84114007",
  ["insuficiencia cardiaca", "insuficiencia cardíaca"]),
 (46271022, "Chronic kidney disease", "Condition", "SNOMED", "Clinical Finding", "S", "709044004",
  ["enfermedad renal crónica", "ERC", "insuficiencia renal crónica"]),
 (255848, "Pneumonia", "Condition", "SNOMED", "Clinical Finding", "S", "233604007", ["neumonía"]),
 (317009, "Asthma", "Condition", "SNOMED", "Clinical Finding", "S", "195967001", ["asma"]),
 (437663, "Fever", "Condition", "SNOMED", "Clinical Finding", "S", "386661006", ["fiebre"]),
 (312437, "Dyspnea", "Condition", "SNOMED", "Clinical Finding", "S", "267036007", ["disnea"]),
 (77670, "Chest pain", "Condition", "SNOMED", "Clinical Finding", "S", "29857009", ["dolor torácico"]),
 (80180, "Osteoarthritis", "Condition", "SNOMED", "Clinical Finding", "S", "396275006", ["artrosis", "osteoartrosis", "osteoartritis"]),
 (192671, "Gastrointestinal hemorrhage", "Condition", "SNOMED", "Clinical Finding", "S", "74474003",
  ["hemorragia digestiva", "hemorragia gastrointestinal", "sangrado digestivo"]),
 (4167217, "Family history of clinical finding", "Observation", "SNOMED", "Context-dependent", "S", "416471007", []),
 (4214956, "History of clinical finding in subject", "Observation", "SNOMED", "Context-dependent", "S", "417662000", []),
 # Fármacos (RxNorm Ingredient)
 (1503297, "metformin", "Drug", "RxNorm", "Ingredient", "S", "6809", ["metformina"]),
 (1341927, "enalapril", "Drug", "RxNorm", "Ingredient", "S", "3827", ["enalapril"]),
 (1308216, "lisinopril", "Drug", "RxNorm", "Ingredient", "S", "29046", ["lisinopril"]),
 (1545958, "atorvastatin", "Drug", "RxNorm", "Ingredient", "S", "83367", ["atorvastatina"]),
 (1112807, "aspirin", "Drug", "RxNorm", "Ingredient", "S", "1191", ["ácido acetilsalicílico", "AAS", "aspirina"]),
 (1307046, "metoprolol", "Drug", "RxNorm", "Ingredient", "S", "6918", ["metoprolol"]),
 (1177480, "ibuprofen", "Drug", "RxNorm", "Ingredient", "S", "5640", ["ibuprofeno"]),
 (43013024, "apixaban", "Drug", "RxNorm", "Ingredient", "S", "1364430", ["apixabán"]),
 (1154343, "albuterol", "Drug", "RxNorm", "Ingredient", "S", "435", ["salbutamol"]),
 (1125315, "acetaminophen", "Drug", "RxNorm", "Ingredient", "S", "161", ["paracetamol"]),
 (956874, "furosemide", "Drug", "RxNorm", "Ingredient", "S", "4603", ["furosemida"]),
 # Mediciones (LOINC)
 (3004410, "Hemoglobin A1c/Hemoglobin.total in Blood", "Measurement", "LOINC", "Lab Test", "S", "4548-4",
  ["HbA1c", "hemoglobina glicosilada", "hemoglobina glicada"]),
 (3004249, "Systolic blood pressure", "Measurement", "LOINC", "Clinical Observation", "S", "8480-6",
  ["presión arterial sistólica", "TAS"]),
 (3012888, "Diastolic blood pressure", "Measurement", "LOINC", "Clinical Observation", "S", "8462-4",
  ["presión arterial diastólica", "TAD"]),
 (3027018, "Heart rate", "Measurement", "LOINC", "Clinical Observation", "S", "8867-4",
  ["FC", "frecuencia cardiaca", "frecuencia cardíaca"]),
 (3025315, "Body weight", "Measurement", "LOINC", "Clinical Observation", "S", "29463-7", ["peso"]),
 (3020891, "Body temperature", "Measurement", "LOINC", "Clinical Observation", "S", "8310-5", ["Tª", "temperatura"]),
 (3016723, "Creatinine [Mass/volume] in Serum or Plasma", "Measurement", "LOINC", "Lab Test", "S", "2160-0", ["creatinina"]),
 (3000963, "Hemoglobin [Mass/volume] in Blood", "Measurement", "LOINC", "Lab Test", "S", "718-7", ["hemoglobina", "Hb"]),
 (40762499, "Oxygen saturation in Arterial blood by Pulse oximetry", "Measurement", "LOINC", "Clinical Observation", "S", "59408-5",
  ["SatO2", "saturación de oxígeno"]),
 (3028437, "Cholesterol in LDL [Mass/volume] in Serum or Plasma by calculation", "Measurement", "LOINC", "Lab Test", "S", "13457-7",
  ["colesterol LDL", "LDL", "LDL colesterol"]),
 # Unidades (UCUM)
 (8554, "percent", "Unit", "UCUM", "Unit", "S", "%", []),
 (8876, "millimeter mercury column", "Unit", "UCUM", "Unit", "S", "mm[Hg]", []),
 (8541, "per minute", "Unit", "UCUM", "Unit", "S", "/min", []),
 (9529, "kilogram", "Unit", "UCUM", "Unit", "S", "kg", []),
 (586323, "degree Celsius", "Unit", "UCUM", "Unit", "S", "Cel", []),
 (8840, "milligram per deciliter", "Unit", "UCUM", "Unit", "S", "mg/dL", []),
 (8713, "gram per deciliter", "Unit", "UCUM", "Unit", "S", "g/dL", []),
 # Otros
 (8507, "MALE", "Gender", "Gender", "Gender", "S", "M", []),
 (8532, "FEMALE", "Gender", "Gender", "Gender", "S", "F", []),
 (9201, "Inpatient Visit", "Visit", "Visit", "Visit", "S", "IP", []),
 (9202, "Outpatient Visit", "Visit", "Visit", "Visit", "S", "OP", []),
 (9203, "Emergency Room Visit", "Visit", "Visit", "Visit", "S", "ER", []),
 (32817, "EHR", "Type Concept", "Type Concept", "Type Concept", "S", "OMOP4976890", []),
 (32858, "NLP", "Type Concept", "Type Concept", "Type Concept", "S", "OMOP4976931", []),
 (4132161, "Oral", "Route", "SNOMED", "Qualifier Value", "S", "26643006", []),
 (4171047, "Intravenous", "Route", "SNOMED", "Qualifier Value", "S", "47625008", []),
 (4142048, "Subcutaneous", "Route", "SNOMED", "Qualifier Value", "S", "34206005", []),
 (45956874, "Inhalation", "Route", "SNOMED", "Qualifier Value", "S", "447694001", []),
]
MAPS = [(2000000001, 201826)]

# Filas REALES de las tablas RELATIONSHIP y DOMAIN del vocabulario OHDSI, verificadas contra
# OHDSI/EunomiaDatasets GiBleed_5.5 (vocabulario v5.0 18-JAN-19). Ver vocab/PROVENANCE.md
RELATIONSHIPS = [
 ("Maps to", "Non-standard to Standard map (OMOP)", 0, 0, "Mapped from", 44818977),
 ("Mapped from", "Standard to Non-standard map (OMOP)", 0, 0, "Maps to", 44818976),
 ("May treat", "May treat (NDF-RT)", 1, 0, "May be treated by", 44818734),
 ("May be treated by", "May be treated by (NDF-RT)", 1, 1, "May treat", 44818832),
 ("Causes", "Causes (SNOMED)", 0, 0, "Caused by", 45754811),
 ("Caused by", "Caused by (SNOMED)", 0, 0, "Causes", 45754810),
 ("Has due to", "Has due to (SNOMED)", 0, 0, "Due to of", 44818780),
 ("Due to of", "Due to of (SNOMED)", 0, 0, "Has due to", 44818878),
]
DOMAINS = [("Condition", "Condition", 19), ("Drug", "Drug", 13), ("Measurement", "Measurement", 21),
           ("Observation", "Observation", 27), ("Procedure", "Procedure", 10), ("Visit", "Visit", 8),
           ("Metadata", "Metadata", 7), ("Relationship", "Relationship", 31)]

out = sys.argv[1] if len(sys.argv) > 1 else "vocab"
os.makedirs(out, exist_ok=True)
def w(name, header, data):
    with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as f:
        wr = csv.writer(f, delimiter="\t", quoting=csv.QUOTE_NONE, lineterminator="\n")
        wr.writerow(header); wr.writerows(data)
w("CONCEPT.csv", ["concept_id","concept_name","domain_id","vocabulary_id","concept_class_id",
                  "standard_concept","concept_code","valid_start_date","valid_end_date","invalid_reason"],
  [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], "19700101", "20991231", "") for r in rows])
w("CONCEPT_SYNONYM.csv", ["concept_id","concept_synonym_name","language_concept_id"],
  [(r[0], s, ES) for r in rows for s in r[7]])
rel = [(r[0], r[0], "Maps to") for r in rows if r[5] == "S"] + [(a, b, "Maps to") for a, b in MAPS]
w("CONCEPT_RELATIONSHIP.csv", ["concept_id_1","concept_id_2","relationship_id","valid_start_date","valid_end_date","invalid_reason"],
  [(a, b, r, "19700101", "20991231", "") for a, b, r in rel])
w("RELATIONSHIP.csv", ["relationship_id","relationship_name","is_hierarchical","defines_ancestry",
                        "reverse_relationship_id","relationship_concept_id"], RELATIONSHIPS)
w("DOMAIN.csv", ["domain_id","domain_name","domain_concept_id"], DOMAINS)
print(f"vocabulario demo escrito en {out}: {len(rows)} conceptos, {len(RELATIONSHIPS)} relaciones, {len(DOMAINS)} dominios")
