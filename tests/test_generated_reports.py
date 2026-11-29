"""The desktop generated download keeps exact bytes; web verifies them with a pin."""
from base64 import b64encode
from hashlib import sha256
from uuid import uuid4
import sqlite3

import pytest

from app import report_archive
from app.db import connect
from test_timecard import enroll
from test_web import request, setup

BASE="/companies/1/reports"
PATH=BASE+"/generated"
MONTH="2026-11"


def selected(c,detail=False,kind="hours"):
    endpoint=f"{BASE}/{kind}"+("/1" if detail else "")+"?month="+MONTH
    r=request(c,"GET",endpoint)
    assert r.status_code==200,r.text
    response=r.json()
    assert response["can_archive"]
    return endpoint, {"kind":kind,"month":MONTH,"request_id":str(uuid4()),
                       "expected_hash":response["archive_sha256"],**({"item_id":1} if detail else {})}


def legacy_download(reply):
    # Shape of GeneratedReportDownload in the audited desktop API.
    return {"fileName":"synthetic.csv","mimeType":"text/csv","contentBase64":b64encode(reply.content).decode("ascii")}


@pytest.mark.parametrize("detail",[False,True])
def test_archive_keeps_exact_bytes_after_card_changes(setup,detail):
    cfg,c=setup
    enroll(c)
    endpoint,data=selected(c,detail)
    direct=request(c,"GET",endpoint+"&format=csv")
    original=legacy_download(direct)
    assert sha256(direct.content).hexdigest()==data["expected_hash"]
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM generated_report").fetchone()[0]==0
    posted=request(c,"POST",PATH,json=data)
    assert posted.status_code==201,posted.text
    info=posted.json()
    assert info["origin"]==("detail" if detail else "page") and info["author"]=="write"
    assert info["size"]==len(direct.content)
    uri=f"{PATH}/{info['id']}/download"
    with connect(cfg.database) as db:
        db.execute("UPDATE employee SET name='Pessoa sintética corrigida' WHERE id=1")
    assert request(c,"GET",endpoint+"&format=csv").content!=direct.content
    replay=request(c,"POST",PATH,json=data)
    assert replay.status_code==200 and replay.json()==info
    assert request(c,"POST",PATH,json={**data,"request_id":str(uuid4())}).status_code==409
    assert request(c,"POST",PATH,json={**data,"kind":"closings"}).status_code==409
    result=request(c,"GET",uri)
    assert result.status_code==200
    assert legacy_download(result)==original
    assert result.headers["x-content-sha256"]==data["expected_hash"]
    assert result.headers["cache-control"]=="no-store"
    assert "attachment" in result.headers["content-disposition"]
    assert "Pessoa sintética corrigida" not in result.text


def test_generated_reports_inaccessible_to_readers_and_other_companies(setup):
    cfg,c=setup
    enroll(c)
    _,data=selected(c)
    r=request(c,"POST",PATH,json=data)
    assert r.status_code==201,r.text
    report_id=r.json()["id"]
    show=f"{PATH}/{report_id}/download"
    listing=f"{PATH}?month={MONTH}"
    with connect(cfg.database) as db:
        db.execute("INSERT INTO membership(username,company_id,role) VALUES('write',2,'operator')")
    assert request(c,"GET",listing,role="view").status_code==404
    assert request(c,"GET",show,role="view").status_code==404
    assert request(c,"POST",PATH,role="view",json=data).status_code==404
    assert request(c,"GET",listing.replace("/1/","/2/")).json()["rows"]==[]
    assert request(c,"GET",show.replace("/1/","/2/")).status_code==404
    assert request(c,"GET",listing+"&kind=issues").json()["rows"]==[]
    assert request(c,"GET",listing+"&limit=51").status_code==422
    assert request(c,"POST",PATH,json={**data,"filename":"cannot-overwrite"}).status_code==422
    with connect(cfg.database) as db:
        with pytest.raises(sqlite3.IntegrityError,match="imutável"):
            db.execute("DELETE FROM generated_report WHERE id=?",(report_id,))
        # Fault injection only in the disposable test database.
        db.execute("DROP TRIGGER generated_report_keep_update")
        db.execute("UPDATE generated_report SET sha256=? WHERE id=?",("0"*64,report_id))
    assert request(c,"GET",show).status_code==409


def test_pagination_retention_cap_and_stale_reports(setup,monkeypatch):
    cfg,c=setup
    enroll(c)
    _,data=selected(c)
    x=request(c,"POST",PATH,json=data).json()
    _,different=selected(c,True)
    y=request(c,"POST",PATH,json=different).json()
    assert x["id"]<y["id"]
    l=f"{PATH}?month={MONTH}&limit=1"
    first=request(c,"GET",l).json()
    second=request(c,"GET",l+"&before="+str(first["next_before"])).json()
    assert [r["id"] for r in first["rows"]+second["rows"]]==[y["id"],x["id"]]
    assert second["next_before"] is None
    monkeypatch.setattr(report_archive,"MAX_COUNT",2)
    assert request(c,"POST",PATH,json={**data,"request_id":str(uuid4())}).status_code==409
    assert request(c,"GET",f"{PATH}/{x['id']}/download").status_code==200
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM generated_report").fetchone()[0]==2
