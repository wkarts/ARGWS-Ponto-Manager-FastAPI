"""Only for the disposable database created by the browser-test launcher."""
from app.auth import hash_password
from app.config import Config
from app.db import connect,initialize
c=Config.from_env()
if c.database.exists():raise SystemExit("Use banco de testes inexistente")
initialize(c.database)
with connect(c.database) as db:
    db.execute("INSERT INTO account VALUES (?,?,1)",("tester",hash_password("teste-ficticio12345")))
    db.execute("INSERT INTO company VALUES (1,'Empresa de teste')")
    db.execute("INSERT INTO device(id,company_id,name,timezone) VALUES (1,1,'REP de teste','America/Bahia')")
    db.execute("INSERT INTO job(device_id,actor,status,available_at,notice) VALUES (1,'fixture','done',0,'Nenhuma marcação encontrada no intervalo')")
