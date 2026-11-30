"""AFD byte storage and parsing for standard marking records recognized by the legacy app."""
import hashlib
from datetime import datetime
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo

LIMIT = 8 * 1024 * 1024


class InvalidAfd(ValueError):
    pass


def parse(original: bytes, timezone: str, *, allow_empty_registers=False):
    if not original or len(original) > LIMIT or b"\x00" in original:
        raise InvalidAfd("Tamanho ou conteúdo AFD inválido")
    original_lines = original.removeprefix(b"\xef\xbb\xbf").split(b"\n")
    marks, registers = {}, {}
    had_boundary = False
    zone = ZoneInfo(timezone)
    for item in original_lines:
        line = item.removesuffix(b"\r")
        if not line:
            continue
        # REP-A/REP-P may append a detached-signature reference line.
        if line == b"ASSINATURA_DIGITAL_EM_ARQUIVO_P7S":
            continue
        if len(line) < 10 or not line[:10].isdigit():
            raise InvalidAfd("Registro AFD sem identificação válida")
        nsr = int(line[:9])
        kind = line[9:10]
        if nsr in (0, 999999999):
            if (nsr == 0 and kind != b"1") or (nsr == 999999999 and not line.isdigit()):
                raise InvalidAfd("Cabeçalho ou rodapé AFD inválido")
            had_boundary = True
            continue
        if kind not in (b"2", b"3", b"4", b"5", b"6", b"7", b"8"):
            raise InvalidAfd("Tipo AFD ainda não homologado nesta versão")
        if nsr in registers and registers[nsr] != line:
            raise InvalidAfd("NSR conflitante dentro do arquivo")
        registers[nsr] = line
        if kind not in (b"3", b"7"):
            continue
        try:
            if line[20:21] == b"T":
                dt = datetime.fromisoformat(line[10:34].decode("ascii"))
                if not dt.tzinfo:
                    raise ValueError
                worker = line[34:46].strip()
            else:
                if kind != b"3":
                    raise ValueError
                dt = datetime.strptime(line[10:22].decode("ascii"), "%d%m%Y%H%M").replace(tzinfo=zone)
                worker = line[22:34].strip()
            if not worker.isdigit() or len(worker) not in (11, 12):
                raise ValueError
        except ValueError as exc:
            raise InvalidAfd("Marcação AFD com data ou trabalhador inválido") from exc
        marks[nsr] = (worker.decode("ascii"), dt.isoformat(), dt.astimezone(zone).date().isoformat(), line)
    if not registers and not (allow_empty_registers and had_boundary):
        raise InvalidAfd("O arquivo não contém registros importáveis")
    return registers, marks


def persist(db, device, filename, original, actor, *, advance=False):
    registers, marks = parse(original, device["timezone"], allow_empty_registers=advance)
    last = device["last_nsr"]
    if advance:
        incoming = sorted(nsr for nsr in registers if nsr > last)
        if incoming and (incoming[0] != last + 1 or incoming[-1] - incoming[0] + 1 != len(incoming)):
            raise InvalidAfd("Lacuna de NSR: checkpoint mantido")
    fingerprint = hashlib.sha256(original).hexdigest()
    filename = PurePosixPath(filename.replace("\\", "/")).name[:140] or "afd.txt"
    existing = db.execute("SELECT id FROM afd WHERE device_id=? AND sha256=?", (device["id"], fingerprint)).fetchone()
    if not existing:
        obj = getattr(db, "objects", None)
        source = "connector" if advance else "upload"
        if obj:
            key = obj.put(device["company_id"], "afd", fingerprint, original)
            db.execute("""INSERT OR IGNORE INTO afd(device_id,sha256,filename,object_key,object_size,origin,actor)
                          VALUES (?,?,?,?,?,?,?)""", (device["id"], fingerprint, filename, key, len(original), source, actor))
        else:
            db.execute("""INSERT OR IGNORE INTO afd(device_id,sha256,filename,original,origin,actor)
                          VALUES (?,?,?,?,?,?)""", (device["id"], fingerprint, filename, original, source, actor))
    afd_id = db.execute("SELECT id FROM afd WHERE device_id=? AND sha256=?", (device["id"], fingerprint)).fetchone()[0]
    db.execute("INSERT OR IGNORE INTO afd_receipt(afd_id,origin,actor,filename) VALUES (?,?,?,?)",
               (afd_id,"connector" if advance else "upload",actor,filename))
    for nsr, line in registers.items():
        checksum = hashlib.sha256(line).hexdigest()
        db.execute("INSERT OR IGNORE INTO register_record(device_id,nsr,content_sha256) VALUES (?,?,?)",
                   (device["id"], nsr, checksum))
        known = db.execute("SELECT content_sha256 FROM register_record WHERE device_id=? AND nsr=?", (device["id"], nsr)).fetchone()
        if known[0] != checksum:
            raise InvalidAfd("NSR já vinculado a registro diferente")
    inserted = 0
    for nsr, (worker, instant, day, line) in marks.items():
        old = db.execute("SELECT raw_line FROM mark WHERE device_id=? AND nsr=?", (device["id"], nsr)).fetchone()
        if old is not None:
            if old["raw_line"] != line:
                raise InvalidAfd("NSR já vinculado a marcação diferente")
            continue
        db.execute(
            "INSERT INTO mark(device_id,nsr,afd_id,worker,occurred_at,local_day,raw_line) VALUES (?,?,?,?,?,?,?)",
            (device["id"], nsr, afd_id, worker, instant, day, line),
        )
        inserted += 1
    if advance and incoming and marks:
        db.execute("UPDATE device SET last_nsr=? WHERE id=?", (incoming[-1], device["id"]))
    return {"afd_id": afd_id, "sha256": fingerprint, "inserted": inserted, "marks_found": len(marks), "duplicates": len(marks)-inserted}
