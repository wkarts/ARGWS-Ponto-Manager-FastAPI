"""Narrow the three proven management scopes; never grant a role or establishment."""
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator

from .timecard import Input

RECEIVE = "batidas:manage"
TREAT = "tratamentos:manage"
CLOSE = "fechamentos:manage"
Capability = Literal["batidas:manage","tratamentos:manage","fechamentos:manage"]
KEYS = (RECEIVE,TREAT,CLOSE)
SCHEMA = """
CREATE TABLE IF NOT EXISTS operational_policy (
 company_id INTEGER NOT NULL REFERENCES company(id),
 username TEXT NOT NULL REFERENCES account(username),
 rules TEXT NOT NULL,
 PRIMARY KEY(company_id,username)
);
"""


class Policy(Input):
    username: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    company_id: int = Field(strict=True,gt=0,le=9223372036854775807)
    rules: list[Capability] | None = Field(max_length=len(KEYS))

    @model_validator(mode="after")
    def check_unique(self):
        if self.rules is not None and len(self.rules)!=len(set(self.rules)):
            raise ValueError("Não repita uma permissão.")
        return self


def _rules(raw):
    try:
        value=json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return []
    if not isinstance(value,list) or any(not isinstance(x,str) or x not in KEYS for x in value):
        return []
    return value


def choices(db,user,company_id,base_write):
    if user["administrator"]:
        return {key:True for key in KEYS}
    if not base_write:
        return {key:False for key in KEYS}
    row=db.execute("SELECT rules FROM operational_policy WHERE company_id=? AND username=?",
                   (company_id,user["username"])).fetchone()
    enabled=_rules(row["rules"]) if row is not None else KEYS
    return {key:key in enabled for key in KEYS}


def require(db,user,cid,key):
    # Call only after the original company/device role was authorized in this transaction.
    if not choices(db,user,cid,True).get(key,False):
        raise HTTPException(404,"Recurso indisponível")


def list_policies(db):
    return [{"company_id":r["company_id"],"username":r["username"],"rules":_rules(r["rules"])}
            for r in db.execute("SELECT company_id,username,rules FROM operational_policy ORDER BY company_id,username")]


def set_policy(db,data):
    prior=db.execute("SELECT rules FROM operational_policy WHERE company_id=? AND username=?",
                     (data.company_id,data.username)).fetchone()
    before=_rules(prior["rules"]) if prior else None
    if data.rules is None:
        db.execute("DELETE FROM operational_policy WHERE company_id=? AND username=?",
                   (data.company_id,data.username))
        return before,None
    after=[key for key in KEYS if key in data.rules]
    db.execute("""INSERT INTO operational_policy(company_id,username,rules) VALUES(?,?,?)
        ON CONFLICT(company_id,username) DO UPDATE SET rules=excluded.rules""",
        (data.company_id,data.username,json.dumps(after,separators=(",",":"))))
    return before,after
