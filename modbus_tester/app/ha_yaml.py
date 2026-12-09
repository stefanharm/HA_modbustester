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


def _entry_from_row(r: dict[str, Any], addr: int, name: str, scan_interval: int) -> tuple[str, dict[str, Any]]:
    """(plattform, eintrag) fuer einen Punkt aus der Liste."""
    reg = r["reg_type"]
    e: dict[str, Any] = {
        "name": name,
        "unique_id": f"{HUB_NAME}_{int(r['slave_id'])}_{reg}_{addr}",
        "slave": int(r["slave_id"]),
        "address": addr,
    }
    if reg in BITS_TYPES:
        e["input_type"] = "coil" if reg == "coil" else "discrete_input"
        e["scan_interval"] = scan_interval
        return "binary_sensors", e
    dt = r["datatype"]
    e["input_type"] = reg
    e["data_type"] = dt
    if dt == "string":
        e["count"] = int(r.get("count") or 1)
    else:
        factor = float(r.get("factor") or 1)
        offset = float(r.get("offset") or 0)
        if factor != 1:
            e["scale"] = factor
        if offset:
            e["offset"] = offset
        prec = max(_decimals(factor), _decimals(offset))
        if dt.startswith("float"):
            prec = max(prec, 2)
        if prec:
            e["precision"] = prec
        if r.get("word_order") == "little" and dt in WIDE_TYPES:
            e["swap"] = "word"
        unit = (r.get("unit") or "").strip()
        if unit:
            e["unit_of_measurement"] = unit
            e["state_class"] = "measurement"
    e["scan_interval"] = scan_interval
    return "sensors", e


def _scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return _num(v)
    s = str(v)
    if s and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", s) and s.lower() not in ("yes", "no", "on", "off", "true", "false", "null", "y", "n"):
        return s
    return _q(s)


def existing_entries() -> dict[str, list[dict[str, Any]]]:
    """Eintraege aus einer vorhandenen, vom Tester erzeugten Package-Datei."""
    out: dict[str, list[dict[str, Any]]] = {"sensors": [], "binary_sensors": []}
    path = paths()["package_file"]
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return out
    if MARKER not in text[:500]:
        return out
    import yaml
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return out
    if HUB_NAME in data and isinstance(data[HUB_NAME], dict):  # include_dir_merge_named
        data = data[HUB_NAME]
    for hub in data.get("modbus") or []:
        if isinstance(hub, dict) and hub.get("name") == HUB_NAME:
            for key in out:
                out[key] = [e for e in (hub.get(key) or []) if isinstance(e, dict) and e.get("unique_id")]
    return out


def build_yaml(conn: dict[str, Any], rows: list[dict[str, Any]], address_base: int,
               scan_interval: int, merge_named: bool = False,
               keep_existing: bool = True) -> tuple[str, list[str], dict[str, int]]:
    """rows: Punkte aus der Liste. Vorhandene Eintraege bleiben erhalten (Liste wird erweitert),
    gleiche Register (Slave + Typ + Adresse) werden aktualisiert.
    Gibt (yaml, hinweise, zaehler) zurueck."""
    notes: list[str] = []
    platforms: dict[str, dict[str, dict[str, Any]]] = {"sensors": {}, "binary_sensors": {}}
    if keep_existing:
        for key, items in existing_entries().items():
            for e in items:
                platforms[key][e["unique_id"]] = e
    before = {k: set(v) for k, v in platforms.items()}
    added = updated = 0
    for r in rows:
        addr = int(r["address"]) - address_base
        if addr < 0 or addr > 65535:
            notes.append(f"Zeile {r.get('line')}: Adresse {r['address']} ungueltig, uebersprungen")
            continue
        name = (r.get("name") or "").strip() or f"Register {r['address']}"
        key, e = _entry_from_row(r, addr, name, scan_interval)
        uid = e["unique_id"]
        # gleiches Register auf der anderen Plattform entfernen (Typ geaendert ist ein anderes Register, uid unterscheidet sich)
        if uid in before[key]:
            updated += 1
        elif uid not in platforms[key]:
            added += 1
        platforms[key][uid] = e

    # doppelte Namen eindeutig machen (HA erzeugt sonst _2-Entitaeten mit Warnungen)
    seen: dict[str, int] = {}
    for key in platforms:
        for e in platforms[key].values():
            n = seen.get(e["name"], 0)
            seen[e["name"]] = n + 1
            if n:
                e["name"] = f"{e['name']} ({n + 1})"

    if not platforms["sensors"] and not platforms["binary_sensors"]:
        raise ValueError("Keine Register ausgewaehlt")

    timeout = max(1, math.ceil(float(conn.get("timeout") or 3)))
    ind = "    " if merge_named else "  "
    out = [
        f"{MARKER} am {datetime.now():%d.%m.%Y %H:%M}.",
        "# Neue Register werden beim Schreiben aus dem Tester ergaenzt, gleiche Register aktualisiert.",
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
    for key in ("sensors", "binary_sensors"):
        items = sorted(platforms[key].values(), key=lambda e: (int(e.get("slave", 1)), str(e.get("input_type")), int(e.get("address", 0))))
        if not items:
            continue
        out.append(f"{ind}  {key}:")
        for e in items:
            first = True
            for k, v in e.items():
                prefix = "- " if first else "  "
                if k in ("name", "unit_of_measurement"):
                    val = _q(str(v))
                else:
                    val = _scalar(v)
                out.append(f"{ind}    {prefix}{k}: {val}")
                first = False
    counts = {"added": added, "updated": updated,
              "kept": sum(len(v) for v in before.values()) - updated,
              "total": sum(len(v) for v in platforms.values())}
    return "\n".join(out) + "\n", notes, counts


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
        stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
        backup = p["package_file"] + f".{stamp}.bak"
        n = 2
        while os.path.exists(backup):
            backup = p["package_file"] + f".{stamp}_{n}.bak"
            n += 1
        shutil.copy2(p["package_file"], backup)
    tmp = p["package_file"] + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p["package_file"])
    return {"path": p["package_file"], "backup": backup}
