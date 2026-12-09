"""Modbus RTU Tester - Backend fuer das Home-Assistant-Add-on.

Stellt eine kleine Web-API bereit (FastAPI) und liefert die Oberflaeche aus.
Alle Buszugriffe laufen ueber einen gemeinsamen Lock, weil RTU nur eine
Anfrage gleichzeitig erlaubt.
"""

from __future__ import annotations

import csv
import glob
import io
import json
import os
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any

import serial.tools.list_ports
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ModbusIOException

import ha_api
import ha_yaml

def _addon_version() -> str:
    for path in (os.path.join(os.path.dirname(__file__), "addon_config.yaml"),
                 os.path.join(os.path.dirname(__file__), "..", "config.yaml")):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("version:"):
                        return line.split(":", 1)[1].strip().strip('"\'')
        except OSError:
            continue
    return "?"


VERSION = _addon_version()

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

app = FastAPI(title="Modbus RTU Tester")

# ---------------------------------------------------------------------------
# Datentypen
# ---------------------------------------------------------------------------

DT = ModbusSerialClient.DATATYPE
DATATYPES: dict[str, tuple[Any, int]] = {
    # name: (pymodbus-Datentyp, Anzahl Register)
    "uint16": (DT.UINT16, 1),
    "int16": (DT.INT16, 1),
    "uint32": (DT.UINT32, 2),
    "int32": (DT.INT32, 2),
    "float32": (DT.FLOAT32, 2),
    "uint64": (DT.UINT64, 4),
    "int64": (DT.INT64, 4),
    "float64": (DT.FLOAT64, 4),
    "string": (DT.STRING, 0),  # Laenge kommt aus "anzahl"
}
REGISTER_TYPES = ("holding", "input", "coil", "discrete")

TYPE_ALIASES = {
    "holding": "holding", "hr": "holding", "holding_register": "holding", "4": "holding", "fc3": "holding",
    "input": "input", "ir": "input", "input_register": "input", "3": "input", "fc4": "input",
    "coil": "coil", "co": "coil", "coils": "coil", "0": "coil", "fc1": "coil",
    "discrete": "discrete", "di": "discrete", "discrete_input": "discrete", "1": "discrete", "fc2": "discrete",
}

EXCEPTION_NAMES = {
    1: "Illegal Function (01)",
    2: "Illegal Data Address (02)",
    3: "Illegal Data Value (03)",
    4: "Slave Device Failure (04)",
    5: "Acknowledge (05)",
    6: "Slave Device Busy (06)",
    10: "Gateway Path Unavailable (0A)",
    11: "Gateway Target Failed (0B)",
}

# ---------------------------------------------------------------------------
# Busverbindung
# ---------------------------------------------------------------------------

bus_lock = threading.RLock()
client: ModbusSerialClient | None = None
conn_settings: dict[str, Any] = {}
last_settings: dict[str, Any] = {}  # bleibt nach dem Trennen erhalten (fuer YAML)
conn_forced = False  # Nutzer hat trotz aktiver HA-Modbus-Integration verbunden
DATA_DIR = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(DATA_DIR, "last_connection.json")


def _load_last_settings() -> None:
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("port"):
            last_settings.update(data)
    except (OSError, ValueError):
        pass


def _save_last_settings() -> None:
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(last_settings, f)
    except OSError:
        pass


_load_last_settings()
traffic: deque[dict[str, Any]] = deque(maxlen=500)
traffic_seq = 0


def _trace(sending: bool, data: bytes) -> bytes:
    global traffic_seq
    traffic_seq += 1
    traffic.append({
        "seq": traffic_seq,
        "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
        "dir": "TX" if sending else "RX",
        "hex": data.hex(" ").upper(),
    })
    return data


def _log_note(text: str) -> None:
    global traffic_seq
    traffic_seq += 1
    traffic.append({"seq": traffic_seq, "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                    "dir": "--", "hex": text})


class ConnectRequest(BaseModel):
    port: str
    baudrate: int = 9600
    parity: str = "N"
    stopbits: int = 1
    bytesize: int = 8
    timeout: float = 1.0
    retries: int = 0
    force: bool = False  # trotz aktiver HA-Modbus-Integration verbinden


def list_ports() -> list[dict[str, str]]:
    ports: dict[str, dict[str, str]] = {}
    for p in serial.tools.list_ports.comports():
        ports[p.device] = {"device": p.device, "label": f"{p.device} - {p.description}"}
    # stabile Namen bevorzugt anbieten
    for path in sorted(glob.glob("/dev/serial/by-id/*")):
        real = os.path.realpath(path)
        ports[path] = {"device": path, "label": f"{os.path.basename(path)} ({real})"}
    for path in sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*")):
        ports.setdefault(path, {"device": path, "label": path})
    return sorted(ports.values(), key=lambda p: (not p["device"].startswith("/dev/serial/by-id"), p["device"]))


def require_client() -> ModbusSerialClient:
    if client is None or not client.connected:
        raise HTTPException(400, "Nicht verbunden. Bitte zuerst oben verbinden.")
    return client


def connect(req: ConnectRequest) -> None:
    global client, conn_settings
    with bus_lock:
        disconnect()
        c = ModbusSerialClient(
            port=req.port, baudrate=req.baudrate, parity=req.parity.upper()[:1],
            stopbits=req.stopbits, bytesize=req.bytesize, timeout=req.timeout,
            retries=req.retries, trace_packet=_trace,
        )
        if not c.connect():
            c.close()
            raise HTTPException(
                400,
                f"Port {req.port} konnte nicht geoeffnet werden. Ist der Adapter eingesteckt "
                "und nicht von einem anderen Programm (z.B. der HA-Modbus-Integration) belegt?",
            )
        client = c
        conn_settings = req.model_dump(exclude={"force"})
        last_settings.clear()
        last_settings.update(conn_settings)
        _save_last_settings()
        global conn_forced
        conn_forced = req.force
        _log_note(f"Verbunden mit {req.port} ({req.baudrate} {req.bytesize}{req.parity}{req.stopbits})")


def disconnect() -> None:
    global client, conn_settings
    with bus_lock:
        if client is not None:
            client.close()
            _log_note("Verbindung getrennt")
        client = None
        conn_settings = {}


# ---------------------------------------------------------------------------
# Lesen / Schreiben eines Punkts
# ---------------------------------------------------------------------------

class Point(BaseModel):
    name: str = ""
    slave_id: int = 1
    address: int
    reg_type: str = "holding"
    datatype: str = "uint16"
    count: int | None = None  # nur fuer string (Register) bzw. Anzahl Bits
    factor: float = 1.0
    offset: float = 0.0  # Wert = Rohwert * Faktor + Offset
    unit: str = ""
    word_order: str = "big"
    write_value: str | None = None


def protocol_address(addr: int, base: int) -> int:
    a = addr - base
    if a < 0 or a > 65535:
        raise ValueError(f"Adresse {addr} ergibt mit Adressbasis {base} keine gueltige Busadresse (0-65535)")
    return a


def _register_count(p: Point) -> int:
    if p.reg_type in ("coil", "discrete"):
        return max(1, p.count or 1)
    if p.datatype not in DATATYPES:
        raise ValueError(f"Unbekannter Datentyp '{p.datatype}'")
    n = DATATYPES[p.datatype][1]
    if p.datatype == "string":
        n = max(1, p.count or 1)
    return n


def _check(resp: Any) -> None:
    if isinstance(resp, ModbusIOException):
        raise TimeoutError("Keine Antwort (Timeout)")
    if resp.isError():
        code = getattr(resp, "exception_code", None)
        if code:
            raise RuntimeError(f"Modbus-Fehler: {EXCEPTION_NAMES.get(code, f'Code {code}')}")
        raise TimeoutError(f"Keine gueltige Antwort ({resp})")


def _fmt_number(v: float) -> str:
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


def read_point(p: Point, base: int) -> dict[str, Any]:
    c = require_client()
    addr = protocol_address(p.address, base)
    n = _register_count(p)
    with bus_lock:
        if p.reg_type == "coil":
            resp = c.read_coils(addr, count=n, device_id=p.slave_id)
        elif p.reg_type == "discrete":
            resp = c.read_discrete_inputs(addr, count=n, device_id=p.slave_id)
        elif p.reg_type == "holding":
            resp = c.read_holding_registers(addr, count=n, device_id=p.slave_id)
        elif p.reg_type == "input":
            resp = c.read_input_registers(addr, count=n, device_id=p.slave_id)
        else:
            raise ValueError(f"Unbekannter Registertyp '{p.reg_type}'")
    _check(resp)
    if p.reg_type in ("coil", "discrete"):
        bits = resp.bits[:n]
        raw = " ".join("1" if b else "0" for b in bits)
        value = raw if n > 1 else ("1 (EIN)" if bits[0] else "0 (AUS)")
        return {"raw": raw, "value": value}
    regs = resp.registers
    raw = " ".join(f"0x{r:04X}" for r in regs)
    decoded = c.convert_from_registers(regs, DATATYPES[p.datatype][0], word_order=p.word_order)
    if p.datatype == "string":
        value = str(decoded).rstrip("\x00 ")
    else:
        scaled = decoded * p.factor if p.factor != 1 else decoded
        value = _fmt_number(scaled + p.offset if p.offset else scaled)
    return {"raw": raw, "value": value}


def _parse_bool(s: str) -> bool:
    v = s.strip().lower()
    if v in ("1", "true", "on", "ein", "an", "ja", "yes"):
        return True
    if v in ("0", "false", "off", "aus", "nein", "no"):
        return False
    raise ValueError(f"'{s}' ist kein gueltiger Schaltwert (0/1, ein/aus)")


def write_point(p: Point, base: int) -> dict[str, Any]:
    c = require_client()
    if p.write_value is None or str(p.write_value).strip() == "":
        raise ValueError("Kein Schreibwert angegeben")
    if p.reg_type in ("input", "discrete"):
        raise ValueError(f"Registertyp '{p.reg_type}' ist nur lesbar")
    addr = protocol_address(p.address, base)
    sval = str(p.write_value).strip().replace(",", ".") if p.datatype != "string" else str(p.write_value)
    with bus_lock:
        if p.reg_type == "coil":
            resp = c.write_coil(addr, _parse_bool(sval), device_id=p.slave_id)
            sent = "0xFF00" if _parse_bool(sval) else "0x0000"
        else:
            dt, _ = DATATYPES[p.datatype]
            if p.datatype == "string":
                regs = c.convert_to_registers(sval, dt)
            else:
                num = float(int(sval, 0)) if sval.lower().startswith("0x") else float(sval)
                num -= p.offset
                if p.factor not in (0, 1):
                    num = num / p.factor
                value: int | float = num if p.datatype.startswith("float") else int(round(num))
                regs = c.convert_to_registers(value, dt, word_order=p.word_order)
            if len(regs) == 1:
                resp = c.write_register(addr, regs[0], device_id=p.slave_id)
            else:
                resp = c.write_registers(addr, regs, device_id=p.slave_id)
            sent = " ".join(f"0x{r:04X}" for r in regs)
    _check(resp)
    return {"raw": sent, "value": str(p.write_value)}


def _error_result(exc: Exception) -> dict[str, Any]:
    msg = str(exc) or exc.__class__.__name__
    if isinstance(exc, ModbusIOException) or "No response received" in msg:
        return {"status": "timeout", "message": "Keine Antwort (Timeout). Slave-ID, Baudrate und Verkabelung pruefen."}
    if isinstance(exc, TimeoutError):
        return {"status": "timeout", "message": msg}
    if isinstance(exc, RuntimeError) and msg.startswith("Modbus-Fehler"):
        return {"status": "modbus_fehler", "message": msg}
    if isinstance(exc, HTTPException):
        return {"status": "fehler", "message": exc.detail}
    return {"status": "fehler", "message": msg}


def execute(p: Point, base: int, action: str, verify: bool = True) -> dict[str, Any]:
    """action: 'read' oder 'write'. Gibt immer ein Ergebnis-Dict zurueck."""
    t0 = time.perf_counter()
    try:
        if action == "write":
            res = write_point(p, base)
            msg = "geschrieben"
            if verify and p.reg_type in ("holding", "coil"):
                try:
                    back = read_point(p, base)
                    res["readback"] = back["value"]
                    msg = f"geschrieben, zurueckgelesen: {back['value']}"
                except Exception as exc:  # noqa: BLE001
                    msg = f"geschrieben, Zuruecklesen fehlgeschlagen: {exc}"
            res.update(status="ok", message=msg)
        else:
            res = read_point(p, base)
            res.update(status="ok", message="")
    except Exception as exc:  # noqa: BLE001
        res = _error_result(exc)
        res.setdefault("raw", "")
        res.setdefault("value", "")
    res["ms"] = round((time.perf_counter() - t0) * 1000)
    return res


# ---------------------------------------------------------------------------
# CSV / Excel-Import
# ---------------------------------------------------------------------------

COLUMN_ALIASES = {
    "name": "name", "bezeichnung": "name", "beschreibung": "name", "description": "name",
    "slave_id": "slave_id", "slave": "slave_id", "slaveid": "slave_id", "geraet": "slave_id",
    "gerät": "slave_id", "device_id": "slave_id", "unit": "slave_id", "unit_id": "slave_id", "id": "slave_id",
    "adresse": "address", "address": "address", "register": "address", "addr": "address",
    "typ": "reg_type", "type": "reg_type", "registertyp": "reg_type", "register_type": "reg_type",
    "funktion": "reg_type", "function": "reg_type", "fc": "reg_type",
    "datentyp": "datatype", "datatype": "datatype", "data_type": "datatype", "format": "datatype",
    "anzahl": "count", "count": "count", "laenge": "count", "länge": "count", "length": "count",
    "faktor": "factor", "factor": "factor", "scale": "factor", "skalierung": "factor", "gain": "factor",
    "offset": "offset", "versatz": "offset", "verschiebung": "offset",
    "einheit": "unit", "unit": "unit", "unit_of_measurement": "unit",
    "wortfolge": "word_order", "word_order": "word_order", "wordorder": "word_order",
    "schreibwert": "write_value", "write_value": "write_value", "wert": "write_value", "value": "write_value",
}

DATATYPE_ALIASES = {
    "u16": "uint16", "uint": "uint16", "word": "uint16", "unsigned": "uint16",
    "s16": "int16", "i16": "int16", "int": "int16", "signed": "int16", "short": "int16",
    "u32": "uint32", "dword": "uint32", "udint": "uint32",
    "s32": "int32", "i32": "int32", "dint": "int32", "long": "int32",
    "f32": "float32", "float": "float32", "real": "float32",
    "u64": "uint64", "s64": "int64", "i64": "int64",
    "f64": "float64", "double": "float64",
    "str": "string", "text": "string", "ascii": "string",
    "bool": "uint16", "bit": "uint16",
}


def _norm_header(h: Any) -> str:
    return str(h or "").strip().lower().replace(" ", "_").replace("-", "_")


def _rows_from_upload(filename: str, data: bytes) -> list[list[Any]]:
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    if name.endswith(".xls"):
        raise ValueError("Altes .xls-Format wird nicht unterstuetzt. Bitte in Excel als .xlsx oder .csv speichern.")
    text = None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("Datei konnte nicht gelesen werden (Zeichensatz)")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
        delim = dialect.delimiter
    except csv.Error:
        delim = ";" if sample.count(";") >= sample.count(",") else ","
    return [row for row in csv.reader(io.StringIO(text), delimiter=delim)]


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def parse_points(filename: str, data: bytes, defaults: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    # (Zeilennummer wie in Excel/Editor, Zellen) - leere Zeilen ueberspringen
    rows = [(n, r) for n, r in enumerate(_rows_from_upload(filename, data), start=1) if any(_cell(c) for c in r)]
    if not rows:
        raise ValueError("Die Datei ist leer")
    # Kopfzeile in den ersten 10 Zeilen suchen (Excel-Listen haben oft einen Titel davor)
    header_idx, mapping = None, {}
    for i, (_, row) in enumerate(rows[:10]):
        m = {}
        for j, h in enumerate(row):
            key = COLUMN_ALIASES.get(_norm_header(h))
            if key and key not in m.values():
                m[j] = key
        if "address" in m.values():
            header_idx, mapping = i, m
            break
    if header_idx is None:
        raise ValueError("Keine Spalte 'adresse' gefunden. Erwartete Kopfzeile z.B.: "
                         "name;slave_id;adresse;typ;datentyp;faktor;schreibwert")
    points, warnings = [], []
    for line_no, row in rows[header_idx + 1:]:
        rec = {mapping[j]: _cell(row[j]) for j in mapping if j < len(row)}
        if not rec.get("address"):
            continue
        try:
            addr_s = rec["address"].lower()
            try:
                address = int(addr_s, 16) if addr_s.startswith("0x") else int(float(addr_s))
            except ValueError:
                raise ValueError(f"Adresse '{rec['address']}' ist keine Zahl") from None
            reg_type = TYPE_ALIASES.get((rec.get("reg_type") or defaults["reg_type"]).lower().replace(" ", "_"))
            if reg_type is None:
                raise ValueError(f"Unbekannter Typ '{rec.get('reg_type')}'")
            dt = (rec.get("datatype") or defaults["datatype"]).lower()
            dt = DATATYPE_ALIASES.get(dt, dt)
            if reg_type in ("holding", "input") and dt not in DATATYPES:
                raise ValueError(f"Unbekannter Datentyp '{rec.get('datatype')}'")
            factor = float((rec.get("factor") or "1").replace(",", "."))
            wo = (rec.get("word_order") or defaults["word_order"]).lower()
            wo = "little" if wo in ("little", "le", "low", "cdab", "swap", "lsw") else "big"
            p = Point(
                name=rec.get("name", ""),
                slave_id=int(float(rec.get("slave_id") or defaults["slave_id"])),
                address=address, reg_type=reg_type, datatype=dt,
                count=int(float(rec["count"])) if rec.get("count") else None,
                factor=factor, word_order=wo,
                offset=float((rec.get("offset") or "0").replace(",", ".")),
                unit=rec.get("unit", ""),
                write_value=rec.get("write_value") or None,
            )
            points.append({"line": line_no, **p.model_dump()})
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Zeile {line_no}: {exc}")
    return points, warnings


# ---------------------------------------------------------------------------
# Massentest (Hintergrund-Thread)
# ---------------------------------------------------------------------------

class Batch:
    def __init__(self) -> None:
        self.points: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []  # Ergebnisse des laufenden Durchgangs
        self.latest: dict[int, dict[str, Any]] = {}  # letztes Ergebnis je Zeile (fuer Export)
        self.warnings: list[str] = []
        self.filename = ""
        self.running = False
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None

    def run(self, base: int, allow_write: bool, delay_ms: int, only_ids: set[int] | None) -> None:
        self.results = []
        self.running = True
        self.cancel.clear()
        try:
            for pt in self.points:
                if self.cancel.is_set():
                    break
                if only_ids is not None and pt["line"] not in only_ids:
                    continue
                p = Point(**{k: v for k, v in pt.items() if k != "line"})
                action = "write" if (allow_write and p.write_value not in (None, "")) else "read"
                res = execute(p, base, action)
                row = {**pt, "action": action, **res}
                self.results.append(row)
                self.latest[pt["line"]] = row
                if delay_ms:
                    time.sleep(delay_ms / 1000)
        finally:
            self.running = False


batch = Batch()


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@app.get("/")
def index() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "index.html"), headers={"Cache-Control": "no-store"})


@app.get("/api/ports")
def api_ports() -> dict[str, Any]:
    return {"ports": list_ports(), "connected": client is not None and client.connected,
            "settings": conn_settings, "last": last_settings, "version": VERSION}


@app.post("/api/connect")
def api_connect(req: ConnectRequest) -> dict[str, Any]:
    if batch.running:
        raise HTTPException(409, "Massentest laeuft gerade")
    if not req.force and ha_api.available():
        st = ha_api.status()
        if st["state"] == "active":
            raise HTTPException(409, {"code": "ha_active", "message":
                "Home Assistant nutzt den Modbus-Adapter gerade. Bitte HA-Modbus pausieren, sonst stoeren sich beide."})
    connect(req)
    return {"connected": True, "settings": conn_settings}


@app.post("/api/disconnect")
def api_disconnect() -> dict[str, Any]:
    if batch.running:
        raise HTTPException(409, "Massentest laeuft gerade")
    disconnect()
    return {"connected": False}


class SingleRequest(Point):
    action: str = "read"
    address_base: int = 0
    line: int | None = None  # gesetzt, wenn aus der Registerliste gesendet wird


@app.post("/api/single")
def api_single(req: SingleRequest) -> dict[str, Any]:
    if batch.running:
        raise HTTPException(409, "Massentest laeuft gerade, bitte warten oder abbrechen")
    p = Point(**req.model_dump(exclude={"action", "address_base", "line"}))
    action = "write" if req.action == "write" else "read"
    res = execute(p, req.address_base, action)
    if req.line is not None:
        # Ergebnis in die Liste uebernehmen, damit es auch im Export landet
        pt = next((x for x in batch.points if x["line"] == req.line), None)
        if pt is not None:
            row = {**pt, "action": action, **res}
            if action == "write":
                row["write_value"] = p.write_value
            batch.latest[req.line] = row
    return res


@app.get("/api/traffic")
def api_traffic(since: int = 0) -> dict[str, Any]:
    return {"entries": [e for e in traffic if e["seq"] > since]}


@app.post("/api/traffic/clear")
def api_traffic_clear() -> dict[str, Any]:
    traffic.clear()
    return {"ok": True}


@app.post("/api/batch/upload")
async def api_batch_upload(
    file: UploadFile = File(...),
    default_slave_id: int = Form(1),
    default_reg_type: str = Form("holding"),
    default_datatype: str = Form("uint16"),
    default_word_order: str = Form("big"),
) -> dict[str, Any]:
    if batch.running:
        raise HTTPException(409, "Massentest laeuft gerade")
    data = await file.read()
    try:
        points, warnings = parse_points(file.filename or "upload.csv", data, {
            "slave_id": default_slave_id, "reg_type": default_reg_type,
            "datatype": default_datatype, "word_order": default_word_order,
        })
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    batch.points, batch.warnings, batch.results, batch.latest = points, warnings, [], {}
    batch.filename = file.filename or ""
    return {"points": points, "warnings": warnings}


class BatchStart(BaseModel):
    address_base: int = 0
    allow_write: bool = False
    delay_ms: int = 0
    only_lines: list[int] | None = None


@app.post("/api/batch/start")
def api_batch_start(req: BatchStart) -> dict[str, Any]:
    require_client()
    if batch.running:
        raise HTTPException(409, "Massentest laeuft bereits")
    if not batch.points:
        raise HTTPException(400, "Keine Datei geladen")
    only = set(req.only_lines) if req.only_lines else None
    batch.thread = threading.Thread(
        target=batch.run, args=(req.address_base, req.allow_write, max(0, req.delay_ms), only), daemon=True)
    batch.running = True
    batch.thread.start()
    return {"started": True}


@app.post("/api/batch/stop")
def api_batch_stop() -> dict[str, Any]:
    batch.cancel.set()
    return {"stopping": True}


@app.get("/api/batch/status")
def api_batch_status(since: int = 0) -> dict[str, Any]:
    return {
        "running": batch.running,
        "total": len(batch.points),
        "done": len(batch.results),
        "results": batch.results[since:],
    }


def _export_cell(v: Any, comma: bool) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v)
    if comma:
        try:
            float(s)
            s = s.replace(".", ",")
        except ValueError:
            pass
    return s


@app.get("/api/batch/export")
def api_batch_export(dezimal: str = "komma") -> Response:
    comma = dezimal != "punkt"
    buf = io.StringIO()
    cols = ["line", "name", "slave_id", "address", "reg_type", "datatype", "count", "factor",
            "offset", "unit", "word_order", "write_value", "action", "status", "value", "raw", "message", "ms"]
    head = ["zeile", "name", "slave_id", "adresse", "typ", "datentyp", "anzahl", "faktor",
            "offset", "einheit", "wortfolge", "schreibwert", "aktion", "status", "wert", "rohwert", "meldung", "antwortzeit_ms"]
    w = csv.writer(buf, delimiter=";")
    w.writerow(head)
    for line in sorted(batch.latest):
        r = batch.latest[line]
        w.writerow([_export_cell(r.get(c), comma) for c in cols])
    stem = os.path.splitext(os.path.basename(batch.filename or "modbus"))[0]
    fname = f"{stem}_ergebnis_{datetime.now():%Y%m%d_%H%M}.csv"
    return Response(
        content="﻿" + buf.getvalue(),  # BOM, damit Excel Umlaute korrekt zeigt
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------------------------------------------------------------------------
# Home Assistant: YAML-Package schreiben
# ---------------------------------------------------------------------------

class HaYamlRequest(BaseModel):
    lines: list[int]
    address_base: int = 0
    scan_interval: int = 30
    overwrite_foreign: bool = False


def _ha_yaml(req: HaYamlRequest) -> tuple[str, list[str], dict[str, Any], dict[str, int]]:
    conn = conn_settings or last_settings
    if not conn:
        raise HTTPException(400, "Keine Verbindungsdaten. Bitte einmal verbinden, damit Port und Baudrate bekannt sind.")
    wanted = set(req.lines)
    rows = [p for p in batch.points if p["line"] in wanted]
    st = ha_yaml.status()
    try:
        text, notes, counts = ha_yaml.build_yaml(conn, rows, req.address_base, max(1, req.scan_interval),
                                                 merge_named=st.get("packages") == "include_dir_merge_named",
                                                 keep_existing=not st.get("foreign_file"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return text, notes, st, counts


@app.get("/api/ha/status")
def api_ha_status() -> dict[str, Any]:
    return ha_yaml.status()


@app.post("/api/ha/preview")
def api_ha_preview(req: HaYamlRequest) -> dict[str, Any]:
    text, notes, st, counts = _ha_yaml(req)
    return {"yaml": text, "notes": notes, "status": st, "counts": counts}


@app.post("/api/ha/write")
def api_ha_write(req: HaYamlRequest) -> dict[str, Any]:
    text, notes, _, counts = _ha_yaml(req)
    try:
        res = ha_yaml.write_package(text, req.overwrite_foreign)
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {**res, "notes": notes, "counts": counts, "status": ha_yaml.status()}


# ---------------------------------------------------------------------------
# Home Assistant: Modbus-Integration pausieren / wieder starten
# ---------------------------------------------------------------------------

def _ha_guard() -> dict[str, Any]:
    """Pause halten: laeuft HA-Modbus wieder (z.B. nach HA-Neustart), sofort erneut stoppen."""
    st = ha_api.status()
    if ha_api.is_paused() and st["state"] in ("active", "partly"):
        try:
            res = ha_api.pause()
            _log_note("HA-Modbus lief wieder (HA-Neustart?), erneut pausiert: " + ", ".join(res["stopped"]))
            time.sleep(1.5)
            st = ha_api.status()
            st["repaused"] = True
        except RuntimeError as exc:
            _log_note(f"Erneutes Pausieren fehlgeschlagen: {exc}")
    return st


def _guard_loop() -> None:
    while True:
        time.sleep(10)
        if ha_api.available() and ha_api.is_paused():
            try:
                with _guard_lock:
                    _ha_guard()
            except Exception:  # noqa: BLE001
                pass


_guard_lock = threading.Lock()
threading.Thread(target=_guard_loop, daemon=True).start()


@app.get("/api/ha/modbus")
def api_ha_modbus() -> dict[str, Any]:
    with _guard_lock:
        st = _ha_guard()
    # HA nutzt den Adapter wieder (z.B. nach HA-Neustart): Tester gibt den Port frei,
    # sonst senden zwei Programme gleichzeitig auf dem Bus
    if st["state"] == "active" and client is not None and not conn_forced and not batch.running:
        disconnect()
        _log_note("Getrennt, weil Home Assistant den Adapter nutzt")
        st["tester_disconnected"] = True
    return st


@app.post("/api/ha/modbus/pause")
def api_ha_modbus_pause() -> dict[str, Any]:
    try:
        res = ha_api.pause()
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    time.sleep(1.5)  # HA schliesst den Port asynchron
    _log_note("HA-Modbus pausiert: " + ", ".join(res["stopped"]))
    for hub, msg in res["failed"].items():
        _log_note(f"HA-Modbus-Hub {hub} nicht gestoppt: {msg}")
    return {**ha_api.status(), **res}


@app.post("/api/ha/modbus/resume")
def api_ha_modbus_resume() -> dict[str, Any]:
    if batch.running:
        raise HTTPException(409, "Massentest laeuft gerade")
    disconnect()  # Tester gibt den Port frei, bevor HA ihn wieder oeffnet
    try:
        ha_api.resume()
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    _log_note("HA-Modbus wieder gestartet (modbus.reload)")
    time.sleep(1.0)
    return ha_api.status()


@app.get("/api/example.csv")
def api_example() -> Response:
    text = (
        "name;slave_id;adresse;typ;datentyp;anzahl;faktor;wortfolge;schreibwert\n"
        "Spannung L1;1;0;input;uint16;;0.1;;\n"
        "Leistung gesamt;1;12;input;int32;;1;big;\n"
        "Temperatur;1;20;holding;float32;;1;big;\n"
        "Sollwert;1;100;holding;int16;;0.1;;21.5\n"
        "Relais 1;1;0;coil;;;;;1\n"
        "Seriennummer;1;200;holding;string;8;;;\n"
    )
    return Response(content="﻿" + text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="beispiel.csv"'})


if __name__ == "__main__":
    import uvicorn

    print(f"Modbus RTU Tester {VERSION}, HA-API-Zugriff: {'ja' if ha_api.available() else 'NEIN (kein SUPERVISOR_TOKEN)'}", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8099")), log_level="warning")
