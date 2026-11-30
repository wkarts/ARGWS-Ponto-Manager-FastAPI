"""Private, immutable archive for generated operational CSVs."""
from hashlib import sha256
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Path, Query, Response
from pydantic import Field, StringConstraints, model_validator

from .db import connect
from .object_store import read_file
from .timecard import Input, MONTH

Kind = Literal["hours", "issues", "closings"]
DIGEST = Annotated[str,StringConstraints(pattern=r"^[a-f0-9]{64}$")]
MAX_ID = 9223372036854775807
MAX_FILE = 512 * 1024
MAX_COUNT = 1000
MAX_BYTES = 64 * 1024 * 1024
Id = Annotated[int,Path(ge=1,le=MAX_ID)]
Before = Annotated[int,Query(ge=1,le=MAX_ID)]
PageSize = Annotated[int,Query(ge=1,le=50)]
SCHEMA = """
CREATE TABLE IF NOT EXISTS generated_report (
 id INTEGER PRIMARY KEY AUTOINCREMENT, company_id INTEGER NOT NULL REFERENCES company(id),
 month TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('hours','issues','closings')),
 origin TEXT NOT NULL CHECK(origin IN ('page','detail')), item_id INTEGER,
 author TEXT NOT NULL REFERENCES account(username), request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
 filename TEXT NOT NULL, content BLOB NOT NULL, sha256 TEXT NOT NULL CHECK(length(sha256)=64),
 size INTEGER NOT NULL CHECK(size>0 AND size=length(content)),
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
 CHECK((origin='page' AND item_id IS NULL) OR (origin='detail' AND item_id IS NOT NULL)),
 UNIQUE(company_id,request_id)
);
CREATE INDEX IF NOT EXISTS generated_report_company_scope ON generated_report(company_id,month,id);
CREATE TRIGGER IF NOT EXISTS generated_report_keep_update BEFORE UPDATE ON generated_report
 BEGIN SELECT RAISE(ABORT,'Relatório gerado imutável'); END;
CREATE TRIGGER IF NOT EXISTS generated_report_keep_delete BEFORE DELETE ON generated_report
 BEGIN SELECT RAISE(ABORT,'Relatório gerado imutável'); END;
"""
META = "id,company_id,month,kind,origin,item_id,author,filename,sha256,size,created_at"
NO_STORE = {"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"}


class Selection(Input):
    month: MONTH
    kind: Kind
    after: int = Field(default=0,ge=0,le=MAX_ID,strict=True)
    limit: int = Field(default=10,ge=1,le=25,strict=True)
    item_id: int | None = Field(default=None,ge=1,le=MAX_ID,strict=True)
    expected_hash: DIGEST
    request_id: UUID

    @model_validator(mode="after")
    def mode(self):
        if self.item_id is not None and (self.after!=0 or self.limit!=10):
            raise ValueError("Não combine detalhe com filtros de lote.")
        return self


def _fingerprint(selection):
    body=selection.model_dump(mode="json",exclude={"request_id"})
    return sha256(json.dumps(body,separators=(",",":"),sort_keys=True).encode()).hexdigest()


def mount(api,config,actor,scope,render):
    @api.post("/reports/generated",status_code=201)
    def generate(company_id:int,data:Selection,response:Response,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company,_=scope(db,user,company_id,True)
            key=str(data.request_id)
            fingerprint=_fingerprint(data)
            prior=db.execute(f"SELECT {META},request_id,fingerprint FROM generated_report WHERE company_id=? AND request_id=?",
                             (company_id,key)).fetchone()
            if prior:
                if prior["author"]!=user["username"] or prior["fingerprint"]!=fingerprint:
                    raise HTTPException(409,"Identificador usado para outro relatório.")
                response.status_code=200
                return {field:prior[field] for field in META.split(",")}
            raw,filename=render(db,company,data)
            if not 0 < len(raw) <= MAX_FILE:
                raise HTTPException(422,"O relatório excede o limite do arquivo; reduza o lote.")
            digest=sha256(raw).hexdigest()
            if digest!=data.expected_hash:
                raise HTTPException(409,"O relatório mudou. Atualize a consulta antes de arquivar.")
            usage=db.execute("SELECT count(*),COALESCE(sum(size),0) FROM generated_report WHERE company_id=?",
                             (company_id,)).fetchone()
            if usage[0]>=MAX_COUNT or usage[1]+len(raw)>MAX_BYTES:
                raise HTTPException(409,"Limite de armazenamento de relatórios da empresa atingido. Nenhum arquivo foi apagado.")
            objects = getattr(db, "objects", None)
            column, stored = ("object_key", objects.put(company_id, "report", digest, raw)) if objects else ("content", raw)
            rid=db.execute(f"""INSERT INTO generated_report(company_id,month,kind,origin,item_id,author,
                request_id,fingerprint,filename,{column},sha256,size) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (company_id,data.month,data.kind,"detail" if data.item_id else "page",data.item_id,user["username"],
                 key,fingerprint,filename,stored,digest,len(raw))).lastrowid
            row=db.execute(f"SELECT {META} FROM generated_report WHERE company_id=? AND id=?",(company_id,rid)).fetchone()
            return dict(row)

    @api.get("/reports/generated")
    def listed(company_id:int,month:MONTH,before:Before|None=None,limit:PageSize=20,kind:Kind|None=None,
               user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            company,_=scope(db,user,company_id,True)
            values=[company_id,month]
            query=f"SELECT {META} FROM generated_report WHERE company_id=? AND month=?"
            if kind is not None:
                query+=" AND kind=?"
                values.append(kind)
            if before is not None:
                query+=" AND id<?"
                values.append(before)
            results=db.execute(query+" ORDER BY id DESC LIMIT ?",(*values,limit+1)).fetchall()
            return {"company":company["name"],"month":month,"rows":[dict(row) for row in results[:limit]],
                    "next_before":results[limit-1]["id"] if len(results)>limit else None}

    @api.get("/reports/generated/{report_id}/download")
    def stored(company_id:int,report_id:Id,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            scope(db,user,company_id,True)
            metadata = ",object_key" if hasattr(db, "objects") else ""
            row=db.execute(f"SELECT content,sha256,size,id{metadata} FROM generated_report WHERE company_id=? AND id=?",
                           (company_id,report_id)).fetchone()
            if row is None:
                raise HTTPException(404,"Relatório gerado indisponível.")
            raw = read_file(db, row, company_id, "report", "content", size_column="size")
            # No client-controlled filename, path or response MIME.
            return Response(raw,media_type="text/csv",headers={**NO_STORE,
                            "X-Content-SHA256":row["sha256"],
                            "Content-Disposition":f'attachment; filename="relatorio-gerado-{row["id"]}.csv"'})
