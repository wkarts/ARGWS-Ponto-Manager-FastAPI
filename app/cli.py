from argparse import ArgumentParser
from getpass import getpass
from uuid import UUID
from zoneinfo import ZoneInfo

from .auth import hash_password
from .config import Config
from .db import connect, initialize


def main():
    parser = ArgumentParser(description="Configuração administrativa local do Ponto Manager Web")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("account")
    p.add_argument("username")
    p.add_argument("--admin", action="store_true")
    p.add_argument("--rotate", action="store_true")
    p = sub.add_parser("company")
    p.add_argument("name")
    p = sub.add_parser("grant")
    p.add_argument("username")
    p.add_argument("company_id", type=int)
    p.add_argument("role", choices=["viewer", "operator"])
    p = sub.add_parser("device")
    p.add_argument("company_id", type=int)
    p.add_argument("name")
    p.add_argument("--establishment-id", type=int, required=True)
    p.add_argument("--uuid", type=UUID, help="Identificador de recepção (legado)")
    p.add_argument("--connector-device-id", type=UUID, help="UUID real no cadastro local do Conector")
    p.add_argument("--timezone", default="America/Bahia")
    p.add_argument("--interval", type=int, default=0)
    args = parser.parse_args()

    config = Config.from_env()
    initialize(config.database)
    if args.command == "account":
        if not 1 <= len(args.username) <= 64 or not args.username.isascii() or ":" in args.username:
            parser.error("usuário inválido")
        text = getpass("Senha: ")
        if not text.isascii():
            parser.error("HTTP Basic desta versão exige senha ASCII")
        if text != getpass("Confirme a senha: "):
            parser.error("senhas diferentes")
        encoded = hash_password(text)
    with connect(config.database) as db:
        if args.command == "account":
            if args.rotate:
                if db.execute("UPDATE account SET password_hash=? WHERE username=?", (encoded, args.username)).rowcount != 1:
                    parser.error("conta não encontrada")
            else:
                db.execute("INSERT INTO account(username,password_hash,administrator) VALUES (?,?,?)", (args.username, encoded, args.admin))
        elif args.command == "company":
            print(db.execute("INSERT INTO company(name) VALUES (?)", (args.name.strip(),)).lastrowid)
        elif args.command == "grant":
            db.execute("""INSERT INTO membership(username,company_id,role) VALUES (?,?,?)
                       ON CONFLICT(username,company_id) DO UPDATE SET role=excluded.role""",
                       (args.username, args.company_id, args.role))
        elif args.command == "device":
            ZoneInfo(args.timezone)
            if args.interval != 0:parser.error("O agendamento ocorre somente no Conector local")
            if not db.execute("SELECT 1 FROM establishment WHERE id=? AND company_id=?", (args.establishment_id,args.company_id)).fetchone():parser.error("Estabelecimento incompatível com a empresa")
            wire_id=args.uuid or args.connector_device_id
            did=db.execute("INSERT INTO device(company_id,establishment_id,name,connector_uuid,timezone,interval_seconds) VALUES (?,?,?,?,?,?)",
                             (args.company_id,args.establishment_id,args.name.strip(),str(wire_id) if wire_id else None,args.timezone,args.interval)).lastrowid
            if args.connector_device_id:
                db.execute("INSERT INTO connector_device_identity(device_id,local_uuid) VALUES(?,?)",
                           (did,str(args.connector_device_id)))
            print(did)


if __name__ == "__main__":
    main()
