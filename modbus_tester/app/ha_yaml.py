"""YAML fuer die Home-Assistant-Modbus-Integration erzeugen und als Package speichern.

Schema nach https://www.home-assistant.io/integrations/modbus/
Die Datei wird als Package unter <HA-Konfig>/packages/modbus_tester.yaml abgelegt.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
from datetime import datetime
from typing import Any

HA_CONFIG_DIR = os.environ.get("HA_CONFIG_DIR", "/homeassistant")
PACKAGE_FILE = "modbus_tester.yaml"
HUB_NAME = "modbus_tester"
MARKER = "# Erzeugt vom Modbus RTU Tester"

BITS_TYPES = ("coil", "discrete")
WIDE_TYPES = ("uint32", "int32", "float32", "uint64", "int64", "float64")


def _q(s: str) -> str:
    """String sicher als YAML-Skalar (JSON-Strings sind gueltiges YAML)."""
    return json.dumps(s, ensure_ascii=False)


def _num(v: float) -> str:
    if float(v).is_integer():
        return str(int(v))
    return repr(float(v))


def _decimals(v: float) -> int:
    if float(v).is_integer():
        return 0
    s = f"{v:.10f}".rstrip("0")
    return len(s.split(".")[1])


def _slug(s: str) -> str:
    s = s.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def paths() -> dict[str, str]:
    return {
        "config_dir": HA_CONFIG_DIR,
        "configuration": os.path.join(HA_CONFIG_DIR, "configuration.yaml"),
        "packages_dir": os.path.join(HA_CONFIG_DIR, "packages"),
        "package_file": os.path.join(HA_CONFIG_DIR, "packages", PACKAGE_FILE),
    }


def packages_mode(conf_text: str) -> str | None:
    """Wie sind Packages in configuration.yaml eingebunden? None = gar nicht."""
    m = re.search(r"^\s*packages:\s*!(include_dir_named|include_dir_merge_named)\s+(\S+)", conf_text, re.M)
    if not m:
        return None
    folder = m.group(2).strip("'\"").rstrip("/")
    if folder != "packages":
        return f"other:{folder}"
    return m.group(1)


def status() -> dict[str, Any]:
    p = paths()
    res: dict[str, Any] = {"available": False, "writable": False, "packages": None,
                           "file_exists": False, "foreign_file": False, "has_own_modbus": False, **p}
    if not os.path.isdir(p["config_dir"]):
        res["message"] = (f"Home-Assistant-Konfiguration nicht gefunden ({p['config_dir']}). "
                          "Laeuft das Tool als Add-on mit Zugriff auf die Konfiguration?")
        return res
    res["available"] = True
    res["writable"] = os.access(p["config_dir"], os.W_OK)
    try:
        with open(p["configuration"], encoding="utf-8") as f:
            conf = f.read()
    except OSError:
        conf = ""
    res["packages"] = packages_mode(conf)
    res["has_own_modbus"] = bool(re.search(r"^modbus\s*:", conf, re.M))
    if os.path.exists(p["package_file"]):
        res["file_exists"] = True
        try:
            with open(p["package_file"], encoding="utf-8") as f:
                res["foreign_file"] = MARKER not in f.read(500)
        except OSError:
            pass
    return res


def build_yaml(conn: dict[str, Any], rows: list[dict[str, Any]], address_base: int,
               scan_interval: int, merge_named: bool = False) -> tuple[str, list[str]]:
    """rows: Punkte aus der Liste (dict wie Point + line). Gibt (yaml, hinweise) zurueck."""
    notes: list[str] = []
    sensors: list[list[str]] = []
    binaries: list[list[str]] = []
    used_names: dict[str, int] = {}
    used_ids: set[str] = set()

    for r in rows:
        addr = int(r["address"]) - address_base
        if addr < 0 or addr > 65535:
            notes.append(f"Zeile {r.get('line')}: Adresse {r['address']} ungueltig, uebersprungen")
            continue
        name = (r.get("name") or "").strip() or f"Register {r['address']}"
        n = used_names.get(name, 0)
        used_names[name] = n + 1
        if n:
            name = f"{name} ({n + 1})"
        reg = r["reg_type"]
        uid = f"{HUB_NAME}_{r['slave_id']}_{reg}_{addr}"
        if uid in used_ids:
            uid = f"{uid}_{r.get('line')}"
        used_ids.add(uid)

        e = [f"- name: {_q(name)}",
             f"  unique_id: {uid}",
             f"  slave: {int(r['slave_id'])}",
             f"  address: {addr}"]
        if reg in BITS_TYPES:
            e.append(f"  input_type: {'coil' if reg == 'coil' else 'discrete_input'}")
            e.append(f"  scan_interval: {scan_interval}")
            binaries.append(e)
            continue

        dt = r["datatype"]
        e.append(f"  input_type: {reg}")
        e.append(f"  data_type: {dt}")
        if dt == "string":
            e.append(f"  count: {int(r.get('count') or 1)}")
        else:
            factor = float(r.get("factor") or 1)
            offset = float(r.get("offset") or 0)
            if factor != 1:
                e.append(f"  scale: {_num(factor)}")
            if offset:
                e.append(f"  offset: {_num(offset)}")
            prec = max(_decimals(factor), _decimals(offset))
            if dt.startswith("float"):
                prec = max(prec, 2)
            if prec:
                e.append(f"  precision: {prec}")
            if r.get("word_order") == "little" and dt in WIDE_TYPES:
                e.append("  swap: word")
            unit = (r.get("unit") or "").strip()
            if unit:
                e.append(f"  unit_of_measurement: {_q(unit)}")
                e.append("  state_class: measurement")
        e.append(f"  scan_interval: {scan_interval}")
        sensors.append(e)

    if not sensors and not binaries:
        raise ValueError("Keine Register ausgewaehlt")

    timeout = max(1, math.ceil(float(conn.get("timeout") or 3)))
    ind = "    " if merge_named else "  "
    out = [
        f"{MARKER} am {datetime.now():%d.%m.%Y %H:%M}.",
        "# Wird beim naechsten Schreiben aus dem Tester ueberschrieben.",
        "# Werte schreiben: Aktion modbus.write_register mit hub: modbus_tester.",
    ]
    if merge_named:
        out.append(f"{HUB_NAME}:")
    out += [
        f"{ind[:-2]}modbus:",
        f"{ind}- name: {HUB_NAME}",
        f"{ind}  type: serial",
        f"{ind}  method: rtu",
        f"{ind}  port: {_q(conn['port'])}",
        f"{ind}  baudrate: {int(conn['baudrate'])}",
        f"{ind}  bytesize: {int(conn.get('bytesize') or 8)}",
        f"{ind}  parity: {str(conn.get('parity') or 'N').upper()[:1]}",
        f"{ind}  stopbits: {int(conn.get('stopbits') or 1)}",
        f"{ind}  timeout: {timeout}",
    ]
    for key, items in (("sensors", sensors), ("binary_sensors", binaries)):
        if not items:
            continue
        out.append(f"{ind}  {key}:")
        for e in items:
            out.extend(f"{ind}    {line}" for line in e)
    return "\n".join(out) + "\n", notes


def write_package(text: str, overwrite_foreign: bool = False) -> dict[str, Any]:
    st = status()
    if not st["available"]:
        raise ValueError(st.get("message", "Home-Assistant-Konfiguration nicht erreichbar"))
    if not st["writable"]:
        raise ValueError("Keine Schreibrechte auf die Home-Assistant-Konfiguration")
    if st["foreign_file"] and not overwrite_foreign:
        raise ValueError(f"{st['package_file']} existiert schon und stammt nicht vom Tester. Nicht ueberschrieben.")
    p = paths()
    os.makedirs(p["packages_dir"], exist_ok=True)
    backup = None
    if os.path.exists(p["package_file"]):
        backup = p["package_file"] + f".{datetime.now():%Y%m%d_%H%M%S}.bak"
        shutil.copy2(p["package_file"], backup)
    tmp = p["package_file"] + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p["package_file"])
    return {"path": p["package_file"], "backup": backup}
