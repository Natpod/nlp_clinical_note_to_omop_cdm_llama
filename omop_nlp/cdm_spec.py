"""Especificación oficial del OMOP CDM (CSV de OHDSI/CommonDataModel) como fuente única de:
DDL de SQLite, tipos de Spark/Hive, validación de filas y checks de calidad genéricos."""
import csv
import os
import re
from dataclasses import dataclass
from typing import Optional

SPEC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cdm_spec")
SQLITE = {"integer": "INTEGER", "bigint": "INTEGER", "float": "REAL"}
SPARK = {"integer": "int", "bigint": "bigint", "float": "double", "date": "date", "datetime": "timestamp"}


def version_tag(version: str) -> str:
    """'5.4' -> 'v54' (sufijo de bases de datos y carpetas)."""
    return "v" + version.replace(".", "")


def available_versions(spec_dir=SPEC_DIR):
    return sorted(d[1:] for d in os.listdir(spec_dir) if d.startswith("v")) if os.path.isdir(spec_dir) else []


@dataclass(frozen=True)
class Field:
    table: str
    name: str
    required: bool
    dtype: str                  # integer | float | date | datetime | varchar
    length: Optional[int]       # varchar(n); None = MAX
    primary_key: bool
    fk_table: Optional[str]
    fk_field: Optional[str]
    fk_domain: Optional[str]

    @property
    def spark_type(self):
        return SPARK.get(self.dtype, "string")


class SpecError(ValueError):
    pass


class CdmSpec:
    def __init__(self, version: str, spec_dir: str = SPEC_DIR):
        self.version = version
        path = os.path.join(spec_dir, f"v{version}", f"OMOP_CDMv{version}_Field_Level.csv")
        if not os.path.exists(path):
            raise SpecError(f"No hay especificación del CDM {version} en {spec_dir} "
                            f"(disponibles: {available_versions(spec_dir)}). Use tools/fetch_cdm_spec.sh {version}")
        na = lambda v: None if v.strip() in ("", "NA") else v.strip()
        self.tables = {}
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                dt = r["cdmDatatype"].strip().lower()
                m = re.fullmatch(r"varchar\((\d+|max)\)", dt)
                fld = Field(
                    table=r["cdmTableName"].strip().lower(), name=r["cdmFieldName"].strip().strip(chr(34)).lower(),   # la spec cita palabras reservadas: "offset"
                    required=r["isRequired"].strip().upper() == "TRUE",
                    dtype="varchar" if m else dt,
                    length=int(m.group(1)) if m and m.group(1) != "max" else None,
                    primary_key=r["isPrimaryKey"].strip().upper() == "TRUE",
                    fk_table=(na(r["fkTableName"]) or "").lower() or None,
                    fk_field=(na(r["fkFieldName"]) or "").lower() or None,
                    fk_domain=na(r["fkDomain"]))
                self.tables.setdefault(fld.table, []).append(fld)

    def fields(self, table):
        if table not in self.tables:
            raise SpecError(f"La tabla '{table}' no existe en el CDM {self.version}")
        return self.tables[table]

    def columns(self, table):
        return [f.name for f in self.fields(table)]

    def sqlite_ddl(self, tables):
        out = []
        for t in tables:
            cols = [f'"{f.name}" {SQLITE.get(f.dtype, "TEXT")}{" NOT NULL" if f.required else ""}'
                    f'{" PRIMARY KEY" if f.primary_key else ""}' for f in self.fields(t)]
            out.append(f"CREATE TABLE {t} (\n  " + ",\n  ".join(cols) + "\n);")
        return "\n".join(out)

    def conform(self, table, row, stats):
        """Valida una fila contra la especificación y la devuelve como tupla en el orden oficial.
        Columna desconocida u obligatoria vacía -> SpecError. varchar(n) demasiado largo -> se
        trunca (práctica habitual en ETL) y se cuenta en stats."""
        fields = self.fields(table)
        unknown = set(row) - {f.name for f in fields}
        if unknown:
            raise SpecError(f"{table}: columnas que no existen en CDM {self.version}: {sorted(unknown)}")
        vals = []
        for f in fields:
            v = row.get(f.name)
            if v is None or v == "":
                if f.required:
                    raise SpecError(f"{table}.{f.name} es obligatoria en CDM {self.version} y viene vacía")
                v = None
            elif f.dtype == "varchar" and f.length and len(str(v)) > f.length:
                v = str(v)[:f.length]
                stats[f"{table}.{f.name}"] = stats.get(f"{table}.{f.name}", 0) + 1
            vals.append(v)
        return tuple(vals)
