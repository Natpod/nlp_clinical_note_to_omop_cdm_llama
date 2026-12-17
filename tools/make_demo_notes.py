"""Genera notas clínicas SINTÉTICAS (ningún dato real) + anotación gold."""
import csv, os, sys
out = sys.argv[1] if len(sys.argv) > 1 else "data"
os.makedirs(out, exist_ok=True)
notes = [
 (1, "PAC-0001", "M", 1958, "OP", "2026-03-10", "Consulta Endocrinología",
"""Paciente: Juan Pérez Gómez. NHC: 1234567. DNI: 12345678Z.
Motivo de consulta: control de diabetes.
Antecedentes personales: HTA, DM2 desde 2015, dislipemia. Niega tabaquismo.
Antecedentes familiares: madre con cáncer de mama. Padre fallecido por infarto agudo de miocardio.
Exploración física: TA 145/90 mmHg, FC 78 lpm, peso 92 kg, Tª 36,5 ºC.
Analítica: HbA1c 7,8 %, creatinina 1,1 mg/dL, colesterol LDL 132 mg/dL.
Juicio clínico: Diabetes mellitus tipo 2 con mal control metabólico. Hipertensión arterial no controlada.
Tratamiento: metformina 850 mg cada 12 horas vo. Enalapril 10 mg cada 24 h. Atorvastatina 40 mg por la noche. Omeprazol 20 mg en el desayuno.
Firmado: Dr. Martínez López. Tel: 912345678."""),
 (2, "PAC-0002", "F", 1947, "ER", "2026-04-02", "Urgencias",
"""Paciente: María Sánchez Ruiz. NHC: 7654321.
Motivo de consulta: disnea y fiebre de 3 días.
Antecedentes personales: EPOC. Fibrilación auricular en tratamiento con apixabán. Insuficiencia cardiaca.
Enfermedad actual: refiere disnea progresiva y fiebre de 38,5. No dolor torácico.
Exploración física: Tª 38,4 ºC, FC 102 lpm, SatO2 89 %, TA 110/65.
Pruebas complementarias: Rx de tórax con condensación en base derecha compatible con neumonía. Se descarta infarto agudo de miocardio.
Analítica: Hb 11,2 g/dL, creatinina 1,6 mg/dL.
Juicio clínico: Neumonía adquirida en la comunidad. Reagudización de EPOC.
Tratamiento: salbutamol inhalado cada 6 horas. Paracetamol 1 g cada 8 h si fiebre. Furosemida 40 mg iv."""),
 (3, "PAC-0003", "M", 1970, "IP", "2026-05-20", "Informe de alta Cardiología",
"""Paciente: Antonio García Torres. NHC: 5550001.
Motivo de ingreso: dolor torácico opresivo de 2 horas de evolución.
Antecedentes personales: sin antecedentes médicos de interés. No HTA ni DM2. Asma en la infancia.
Antecedentes familiares: hermano con diabetes tipo 2.
Evolución: ECG con elevación del ST. Troponina elevada. Se confirma infarto agudo de miocardio y se realiza cateterismo con implante de stent.
Analítica: hemoglobina 14,1 g/dL, LDL 160 mg/dL.
Diagnóstico principal: Infarto agudo de miocardio.
Tratamiento al alta: ácido acetilsalicílico 100 mg cada 24 h, atorvastatina 80 mg en la cena, metoprolol 50 mg cada 12 h. Suspender ibuprofeno."""),
 (4, "PAC-0001", "M", 1958, "OP", "2026-09-15", "Revisión Atención Primaria",
"""Revisión en consulta. Paciente con DM2 e HTA en seguimiento.
Exploración física: TA 132/84 mmHg. Peso 89 kg.
Analítica: HbA1c 6,9 %. Creatinina 1,5 mg/dL.
Juicio clínico: Posible enfermedad renal crónica, se solicita nueva analítica para descartar.
Tratamiento: mantiene metformina 850 mg cada 12 h. Se pauta atorvastatina 20 mg."""),
 (5, "PAC-0004", "F", 1985, "OP", "2026-10-01", "Consulta Neumología",
"""Paciente: Laura Fernández Díaz. Teléfono: 600123456. Correo: laura.fd@correo.es
Motivo de consulta: crisis de asma.
Antecedentes personales: sin alergias conocidas.
Antecedentes familiares: padre con HTA.
Enfermedad actual: disnea y sibilancias desde hace 2 días tras infección respiratoria. Niega fiebre.
Exploración física: SatO2 95 %, FC 88 lpm, Tª 36,8 ºC.
Juicio clínico: Exacerbación de asma leve.
Tratamiento: salbutamol 2 inhalaciones cada 4-6 h. Budesonida 200 mcg cada 12 h inhalada."""),
 (6, "PAC-0005", "F", 1950, "ER", "2026-11-20", "Urgencias - Digestivo",
"""Paciente: Rosa Martín Gil. NHC: 4440001.
Motivo de consulta: melenas de 24 horas.
Antecedentes personales: artrosis en tratamiento con ibuprofeno. HTA en tratamiento con enalapril.
Enfermedad actual: hemorragia digestiva secundaria a ibuprofeno. Fiebre secundaria a neumonía. No disnea.
Analítica: hemoglobina 8,9 g/dL.
Juicio clínico: Hemorragia digestiva alta por AINE.
Tratamiento: suspender ibuprofeno. Paracetamol 1 g cada 8 h para la artrosis."""),
]
with open(os.path.join(out, "notes.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["note_source_id","person_source_value","gender","year_of_birth","visit_type","note_date","note_title","note_text"])
    w.writerows(notes)

# Gold: (note, dominio, concept_id, aserción, valor)
C, D, M = "Condition", "Drug", "Measurement"
gold = [
 (1,C,320128,"present",""),(1,C,201826,"present",""),(1,C,432867,"present",""),
 (1,C,4112853,"family",""),(1,C,4329847,"family",""),
 (1,M,3004249,"present","145"),(1,M,3012888,"present","90"),(1,M,3027018,"present","78"),
 (1,M,3025315,"present","92"),(1,M,3020891,"present","36.5"),(1,M,3004410,"present","7.8"),
 (1,M,3016723,"present","1.1"),(1,M,3028437,"present","132"),
 (1,D,1503297,"present",""),(1,D,1341927,"present",""),(1,D,1545958,"present",""),
 (2,C,312437,"present",""),(2,C,437663,"present",""),(2,C,437663,"uncertain",""),
 (2,C,255573,"present",""),(2,C,313217,"present",""),(2,C,316139,"present",""),
 (2,C,77670,"negated",""),(2,C,255848,"uncertain",""),(2,C,255848,"present",""),(2,C,4329847,"negated",""),
 (2,M,3020891,"present","38.4"),(2,M,3027018,"present","102"),(2,M,40762499,"present","89"),
 (2,M,3004249,"present","110"),(2,M,3012888,"present","65"),(2,M,3000963,"present","11.2"),(2,M,3016723,"present","1.6"),
 (2,D,43013024,"present",""),(2,D,1154343,"present",""),(2,D,1125315,"present",""),(2,D,956874,"present",""),
 (3,C,77670,"present",""),(3,C,320128,"negated",""),(3,C,201826,"negated",""),(3,C,317009,"history",""),
 (3,C,201826,"family",""),(3,C,4329847,"present",""),
 (3,M,3000963,"present","14.1"),(3,M,3028437,"present","160"),
 (3,D,1112807,"present",""),(3,D,1545958,"present",""),(3,D,1307046,"present",""),(3,D,1177480,"present",""),
 (4,C,201826,"present",""),(4,C,320128,"present",""),(4,C,46271022,"uncertain",""),
 (4,M,3004249,"present","132"),(4,M,3012888,"present","84"),(4,M,3025315,"present","89"),
 (4,M,3004410,"present","6.9"),(4,M,3016723,"present","1.5"),
 (4,D,1503297,"present",""),(4,D,1545958,"present",""),
 (5,C,317009,"present",""),(5,C,320128,"family",""),(5,C,312437,"present",""),(5,C,437663,"negated",""),
 (5,M,40762499,"present","95"),(5,M,3027018,"present","88"),(5,M,3020891,"present","36.8"),
 (5,D,1154343,"present",""),
 (6,C,80180,"present",""),(6,C,320128,"present",""),(6,C,192671,"present",""),(6,C,437663,"present",""),
 (6,C,255848,"present",""),(6,C,312437,"negated",""),
 (6,M,3000963,"present","8.9"),
 (6,D,1177480,"present",""),(6,D,1341927,"present",""),(6,D,1125315,"present",""),
]
with open(os.path.join(out, "gold.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["note_source_id","domain","concept_id","assertion","value"]); w.writerows(gold)
# Gold de RELACIONES: (nota, tipo, concepto origen, concepto destino)
#   indication    fármaco -> diagnóstico que trata      ("X en tratamiento con Y", "Y para X", "Y si X")
#   adverse_effect fármaco -> diagnóstico que causa     ("X secundaria a Y", "Y provoca X")
#   due_to        diagnóstico -> diagnóstico causa      ("X secundaria a Z", "X en contexto de Z")
gold_rel = [
 (2, "indication", 43013024, 313217),   # Fibrilación auricular en tratamiento con apixabán
 (2, "indication", 1125315, 437663),    # Paracetamol ... si fiebre (fiebre hipotética: sólo staging)
 (6, "indication", 1177480, 80180),     # artrosis en tratamiento con ibuprofeno
 (6, "indication", 1341927, 320128),    # HTA en tratamiento con enalapril
 (6, "adverse_effect", 1177480, 192671),  # hemorragia digestiva secundaria a ibuprofeno
 (6, "due_to", 437663, 255848),         # Fiebre secundaria a neumonía
 (6, "indication", 1125315, 80180),     # Paracetamol ... para la artrosis
]
with open(os.path.join(out, "gold_relations.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["note_source_id","relation_type","concept_id_1","concept_id_2"]); w.writerows(gold_rel)
print(f"{len(notes)} notas, {len(gold)} anotaciones gold en {out}")
