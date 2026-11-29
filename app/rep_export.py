"""Offline TXT layouts matching the legacy desktop's file serialization, not device certification."""
import re
import unicodedata
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from .timecard import Input


Brand = Literal["henry", "evo", "blue", "dimep", "generic"]
Kind = Literal["company", "employees"]
RawDoc = Annotated[str, StringConstraints(strip_whitespace=True, max_length=30)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
UF = re.compile(r"^(AC|AL|AP|AM|BA|CE|DF|ES|GO|MA|MT|MS|MG|PA|PB|PR|PE|PI|RJ|RN|RS|RO|RR|SC|SP|SE|TO)$")
PREFIX = dict(henry="HENRY", evo="EVO", blue="BLUE", dimep="DIMEP", generic="REPGEN")
LINES = {"evo": (";", "COLAB"), "blue": (",", None), "dimep": ("\t", "FUNC"), "generic": ("|", "FUNC")}
EMPTY = {"cpf": "", "pis": "", "registration": "", "included": False}

REP_SCHEMA = """
CREATE TABLE IF NOT EXISTS rep_company (
 company_id INTEGER PRIMARY KEY REFERENCES company(id),
 document TEXT NOT NULL, city TEXT NOT NULL, state TEXT NOT NULL,
 actor TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS rep_employee (
 employee_id INTEGER PRIMARY KEY REFERENCES employee(id),
 cpf TEXT NOT NULL, pis TEXT NOT NULL, registration TEXT NOT NULL,
 included INTEGER NOT NULL CHECK(included IN (0,1)),
 actor TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS rep_export_log (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES company(id),
 actor TEXT NOT NULL, brand TEXT NOT NULL, kind TEXT NOT NULL,
 reference_day TEXT, total INTEGER NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS rep_export_company_log ON rep_export_log(company_id,id DESC);
"""


def digits(text):
    return "".join(c for c in text if "0" <= c <= "9")


def document(value, lengths, *, optional=False):
    if not value and optional:
        return ""
    normalized = digits(value)
    if not re.fullmatch(r"[0-9 ./-]+",value) or len(normalized) not in lengths or len(set(normalized))==1:
        raise ValueError("Documento com formato ou quantidade de dígitos inválidos")
    return normalized


def clean_text(value, separators=""):
    safe = "".join(" " if c in separators else c for c in value)
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in safe):
        raise ValueError("Texto contém quebra de linha ou caractere de controle")
    return safe


def label(value, separators):
    text = clean_text(value,separators)
    if not text.strip():
        raise ValueError("Texto obrigatório está vazio após tratar delimitadores")
    return text


class CompanyProfile(Input):
    document: RawDoc
    city: Text
    state: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=2, max_length=2)]

    @field_validator("document")
    @classmethod
    def doc(cls, value):
        return document(value,(11,14))

    @field_validator("city")
    @classmethod
    def city_text(cls, value):
        label(value,"|")
        return value

    @field_validator("state")
    @classmethod
    def uf(cls, value):
        if not UF.fullmatch(value):
            raise ValueError("UF brasileira inválida")
        return value


class EmployeeProfile(Input):
    cpf: RawDoc = ""
    pis: RawDoc = ""
    registration: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""
    included: bool = Field(default=False,strict=True)

    @field_validator("cpf", "pis")
    @classmethod
    def ids(cls, value):
        return document(value,(11,),optional=True)

    @field_validator("registration")
    @classmethod
    def code(cls,value):
        clean_text(value)
        if any(c in value for c in "|;,[]"):
            raise ValueError("Matrícula contém delimitador de um leiaute REP")
        return value

    @model_validator(mode="after")
    def selection(self):
        if self.included and (not self.cpf or not self.registration):
            raise ValueError("Informe CPF e matrícula antes de incluir o colaborador")
        return self


class Export(Input):
    reference_day: date | None = None


def company_txt(brand, company_id, name, profile):
    return "|".join((PREFIX[brand], "EMPRESA", str(company_id), profile["document"],
                    label(name,"|"),label(profile["city"],"|"),profile["state"])).encode("utf-8")


def worker_fields(brand, company_id, row):
    registration = row["registration"]
    if brand=="henry":
        # The legacy formatter normalized digits or fell back to CPF. Do not emit an inferred registration.
        identifier = digits(registration)
        if not identifier or not re.fullmatch(r"[0-9 ./-]+",registration):
            raise ValueError("Matrícula Henry precisa ser numérica (preenchida explicitamente)")
        return ("1+1+I","0"+row["cpf"],label(row["name"],"[|"),"1","1",identifier), "[", identifier
    if not row["pis"]:
        raise ValueError("PIS não informado para este leiaute")
    separator, record = LINES[brand]
    core = (str(company_id),registration,label(row["name"],separator),row["cpf"],row["pis"])
    prefix = (PREFIX[brand],record) if record else (PREFIX[brand],)
    return prefix+core, separator, registration


def employees_txt(brand, company_id, company_name, employees):
    lines = [] if brand=="henry" else ["|".join((PREFIX[brand],"EMPRESA",label(company_name,"|")))]
    registrations, cpfs = set(),set()
    for row in employees:
        try:
            fields,separator,identifier=worker_fields(brand,company_id,row)
            if identifier in registrations or row["cpf"] in cpfs:
                raise ValueError("CPF ou matrícula duplicada após normalização")
        except ValueError as e:
            raise ValueError(f'Colaborador #{row["id"]}: {e}') from None
        registrations.add(identifier)
        cpfs.add(row["cpf"])
        lines.append(separator.join(fields))
    return (("\n\n" if brand=="henry" else "")+"\r\n".join(lines)).encode("utf-8")


def file_name(brand, kind, company_id):
    if kind=="company":
        return f"rep_empresa_{brand}_{company_id}.txt"
    if brand=="henry":
        return "rep_colaboraador.txt"
    return f"rep_funcionarios_{brand}_{company_id}.txt"
