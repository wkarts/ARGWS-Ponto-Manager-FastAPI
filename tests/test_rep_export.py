import pytest
from app.db import connect
from test_web import setup, request


ROOT="/companies/1"
PATH=ROOT+"/rep-export"


def make_person(c,name,worker,admitted="2026-01-01",dismissed=None):
    r=request(c,"POST",ROOT+"/people",json=dict(name=name,identifier=worker,admitted=admitted,dismissed=dismissed))
    assert r.status_code==201,r.text
    return r.json()["id"]


def put_person(c,eid,cpf="100.100.100-01",pis="200.20020.20-8",registration="009",included=True,**opts):
    return request(c,"PUT",PATH+f"/employees/{eid}",json=dict(cpf=cpf,pis=pis,registration=registration,included=included),**opts)


def dl(c,b,k,day=None,role="write",path=PATH):
    return request(c,"POST",f"{path}/{b}/{k}",role,json=dict(reference_day=day) if day else {})


COMPANY=dict(document="12.345.678/0001-90",city="São|Paulo",state="sp")
PERSON_A=dict(cpf="10010010001",pis="20020020208",registration="009")
PERSON_B=dict(cpf="10010010002",pis="20020020209",registration="010")


# Fixed synthetic examples independently transcribed from the pinned desktop format rules.
@pytest.mark.parametrize("brand,prefix,want",[
    ("henry","HENRY","\n\n1+1+I[010010010001[Ana;  ,Ç[1[1[009\r\n1+1+I[010010010002[Beto Lima[1[1[010"),
    ("evo","EVO","EVO|EMPRESA|Teste\r\nEVO;COLAB;1;009;Ana [|,Ç;10010010001;20020020208\r\nEVO;COLAB;1;010;Beto Lima;10010010002;20020020209"),
    ("blue","BLUE","BLUE|EMPRESA|Teste\r\nBLUE,1,009,Ana;[| Ç,10010010001,20020020208\r\nBLUE,1,010,Beto Lima,10010010002,20020020209"),
    ("dimep","DIMEP","DIMEP|EMPRESA|Teste\r\nDIMEP\tFUNC\t1\t009\tAna;[|,Ç\t10010010001\t20020020208\r\nDIMEP\tFUNC\t1\t010\tBeto Lima\t10010010002\t20020020209"),
    ("generic","REPGEN","REPGEN|EMPRESA|Teste\r\nREPGEN|FUNC|1|009|Ana;[ ,Ç|10010010001|20020020208\r\nREPGEN|FUNC|1|010|Beto Lima|10010010002|20020020209"),
])
def test_bytes_match_legacy_serializer(setup,brand,prefix,want):
    _,c=setup
    assert request(c,"PUT",PATH+"/company",json=COMPANY).status_code==200
    b=make_person(c,"Beto Lima","38000038002");assert put_person(c,b,**PERSON_B).status_code==200
    a=make_person(c,"Ana;[|,Ç","38000038001");assert put_person(c,a,**PERSON_A).status_code==200
    # An unconfigured collaborator must never be exported or derived from AFD identifier.
    make_person(c,"Teste excluído","38000038003")
    org=dl(c,brand,"company")
    assert org.status_code==200,org.text
    assert org.content==(prefix+"|EMPRESA|1|12345678000190|Teste|São Paulo|SP").encode("utf-8")
    assert org.headers["content-disposition"]==f'attachment; filename="rep_empresa_{brand}_1.txt"'
    r=dl(c,brand,"employees","2026-11-23");assert r.status_code==200,r.text
    assert r.content==want.encode("utf-8")
    name="rep_colaboraador.txt" if brand=="henry" else f"rep_funcionarios_{brand}_1.txt"
    assert r.headers["content-disposition"]==f'attachment; filename="{name}"'
    assert r.headers["content-type"]=="text/plain; charset=utf-8" and r.headers["x-record-count"]=="2"
    assert r.headers["cache-control"]=="no-store"
    assert not r.content.endswith(b"\r\n") and not r.content.startswith(b"\xef\xbb\xbf")
    overview=request(c,"GET",PATH).json()
    assert len(overview["history"])==2 and overview["history"][0]["actor"]=="write"
    assert not any("cpf" in p or "pis" in p for p in overview["employees"])


def test_rep_registration_fails_closed_and_preserves_scope(setup):
    cfg,c=setup;a=make_person(c,"Ana","38000038001",dismissed="2026-11-23")
    with connect(cfg.database) as db:
        b=db.execute("INSERT INTO employee(company_id,identifier,name,admitted) VALUES (2,'38000038001','Outra','2026-01-01')").lastrowid
    assert request(c,"GET",PATH+"",role="view").status_code==404
    assert request(c,"GET",PATH+f"/employees/{a}",role="view").status_code==404
    assert request(c,"GET",PATH+f"/employees/{b}").status_code==404
    assert request(c,"GET","/companies/2/rep-export").status_code==404
    assert dl(c,"henry","company",role="view").status_code==404
    assert dl(c,"henry","company").status_code==409
    assert dl(c,"henry","company",path="/companies/2/rep-export").status_code==404
    assert dl(c,"nao-existe","company").status_code==422
    assert request(c,"POST",PATH+"/henry/company",headers={"sec-fetch-site":"cross-site"},json={}).status_code==403
    assert dl(c,"henry","employees","2026-11-23").status_code==409
    assert dl(c,"henry","employees").status_code==422
    assert put_person(c,a,registration="").status_code==422
    assert put_person(c,a,included=False,cpf="",pis="",registration="").status_code==200
    assert put_person(c,a,cpf="10010010001\nextra").status_code==422
    assert put_person(c,a,registration="009;new").status_code==422
    assert put_person(c,a,registration="M009",pis="").status_code==200
    assert dl(c,"henry","employees","2026-11-23").status_code==422
    assert dl(c,"evo","employees","2026-11-23").status_code==422
    assert put_person(c,a,pis="",registration="0-09").status_code==200
    assert dl(c,"henry","employees","2026-11-24").status_code==409
    assert dl(c,"henry","employees","2026-11-23").status_code==200
    assert len(request(c,"GET",PATH).json()["history"])==1
    assert request(c,"PUT",PATH+"/company",json=dict(COMPANY,state="ZZ")).status_code==422


def test_duplicate_and_newline_abort_whole_download_without_log(setup):
    cfg,c=setup
    a=make_person(c,"Ana","38000038001")
    b=make_person(c,"Beto","38000038002")
    assert put_person(c,a,registration="0-09").status_code==200
    assert put_person(c,b,registration="009",cpf="10010010002").status_code==200
    r=dl(c,"henry","employees","2026-11-23");assert r.status_code==422 and "duplicada" in r.json()["detail"]
    assert put_person(c,b,registration="010",cpf="10010010002").status_code==200
    with connect(cfg.database) as db:
        db.execute("UPDATE employee SET name=? WHERE id=?", ("Nome\r\nNovo registro",b))
    r=dl(c,"dimep","employees","2026-11-23");assert r.status_code==422 and "controle" in r.json()["detail"]
    assert not request(c,"GET",PATH).json()["history"]
