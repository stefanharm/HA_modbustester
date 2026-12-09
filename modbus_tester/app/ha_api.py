"""Home-Assistant-Modbus-Integration pausieren und wieder starten.

Laeuft ueber den Supervisor-Proxy der HA-REST-API (Add-on braucht
``homeassistant_api: true``). Pausieren = Aktion ``modbus.stop`` fuer den Hub,
HA schliesst dabei den seriellen Port sofort. Wieder an = ``modbus.reload``,
HA liest die Modbus-YAML neu ein und oeffnet den Port wieder.
Nach einem HA-Neustart ist Modbus automatisch wieder an.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

API_URL = os.environ.get("HA_API_URL", "http://supervisor/core/api")
HUB = os.environ.get("HA_MODBUS_HUB", "modbus_tester")

# Anzahl Modbus-Entitaeten und wie viele davon "unavailable" sind
_STATUS_TEMPLATE = (
    "{% set e = integration_entities('modbus') %}"
    "{{ e | count }};{{ e | select('is_state', 'unavailable') | list | count }}"
)


def _token() -> str | None:
    tok = os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HA_TOKEN")
    if tok:
        return tok
    # Unter s6-overlay (HA-Basisimage) landen die Container-Variablen oft nur hier
    for path in ("/run/s6/container_environment/SUPERVISOR_TOKEN",
                 "/var/run/s6/container_environment/SUPERVISOR_TOKEN"):
        try:
            with open(path, encoding="utf-8") as f:
                tok = f.read().strip()
            if tok:
                return tok
        except OSError:
            continue
    return None


def available() -> bool:
    return bool(_token())


def _call(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 15) -> str:
    tok = _token()
    if not tok:
        raise RuntimeError("Kein Zugriff auf Home Assistant (laeuft das Tool als Add-on?)")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        API_URL + path, data=data, method=method,
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")[:300]
        if exc.code == 400 and "modbus" in path:
            raise RuntimeError(f"Home Assistant kennt den Hub '{HUB}' nicht oder Modbus ist nicht geladen ({text})") from None
        raise RuntimeError(f"Home Assistant antwortet mit Fehler {exc.code}: {text}") from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Home Assistant nicht erreichbar: {exc}") from None


HUB_TYPES = ("serial", "tcp", "udp", "rtuovertcp")
SKIP_DIRS = {".storage", "custom_components", "deps", "www", "tts", "backups", ".cloud", "node_modules", "blueprints", ".git"}


class _TolerantLoader:
    """yaml-Loader, der !include, !secret usw. einfach ignoriert."""
    _cls = None

    @classmethod
    def get(cls):
        if cls._cls is None:
            import yaml

            class L(yaml.SafeLoader):
                pass
            L.add_multi_constructor("!", lambda loader, suffix, node: None)
            cls._cls = L
        return cls._cls


def _hubs_in(obj: Any, out: set[str], depth: int = 0) -> None:
    if depth > 6:
        return
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj) and \
                any(x.get("type") in HUB_TYPES and x.get("name") for x in obj):
            for x in obj:
                if x.get("type") in HUB_TYPES and x.get("name"):
                    out.add(str(x["name"]))
            return
        for x in obj:
            _hubs_in(x, out, depth + 1)
    elif isinstance(obj, dict):
        for v in obj.values():
            _hubs_in(v, out, depth + 1)


def find_hubs(config_dir: str | None = None) -> list[str]:
    """Namen aller Modbus-Hubs aus den YAML-Dateien der HA-Konfiguration."""
    import yaml
    config_dir = config_dir or os.environ.get("HA_CONFIG_DIR", "/homeassistant")
    hubs: set[str] = set()
    if not os.path.isdir(config_dir):
        return [HUB]
    for root, dirs, files in os.walk(config_dir):
        rel = os.path.relpath(root, config_dir)
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        if rel.count(os.sep) > 3:
            continue
        for fn in files:
            if not fn.endswith((".yaml", ".yml")) or fn == "secrets.yaml":
                continue
            path = os.path.join(root, fn)
            try:
                if os.path.getsize(path) > 2_000_000:
                    continue
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                if "modbus" not in text and not any(f"type: {t}" in text for t in HUB_TYPES):
                    continue
                for doc in yaml.load_all(text, Loader=_TolerantLoader.get()):
                    _hubs_in(doc, hubs)
            except Exception:  # noqa: BLE001 - kaputte Dateien ueberspringen
                continue
    return sorted(hubs) or [HUB]


_DATA_DIR = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else os.path.dirname(os.path.abspath(__file__))
_PAUSE_FILE = os.path.join(_DATA_DIR, "ha_modbus_paused")

# Pause bleibt bestehen (auch ueber HA- und Add-on-Neustarts), bis "Wieder an" geklickt wird
_paused_by_tool = os.path.exists(_PAUSE_FILE)


def _set_paused(value: bool) -> None:
    global _paused_by_tool
    _paused_by_tool = value
    try:
        if value:
            with open(_PAUSE_FILE, "w", encoding="utf-8") as f:
                f.write("1")
        elif os.path.exists(_PAUSE_FILE):
            os.remove(_PAUSE_FILE)
    except OSError:
        pass


def is_paused() -> bool:
    return _paused_by_tool


def status() -> dict[str, Any]:
    res: dict[str, Any] = {"available": available(), "hub": HUB, "state": "unknown",
                           "entities": 0, "unavailable": 0, "paused_by_tool": _paused_by_tool}
    if not res["available"]:
        res["message"] = "Kein Zugriff auf Home Assistant (kein SUPERVISOR_TOKEN im Add-on)"
        return res
    try:
        out = _call("POST", "/template", {"template": _STATUS_TEMPLATE}, timeout=8).strip()
        total, unavail = (int(x) for x in out.split(";"))
    except (RuntimeError, ValueError) as exc:
        res["message"] = str(exc)
        return res
    res["entities"], res["unavailable"] = total, unavail
    if total == 0:
        res["state"] = "none"  # keine Modbus-Entitaeten in HA, Port ist frei
    elif unavail == total and _paused_by_tool:
        res["state"] = "paused"
    elif unavail == total:
        res["state"] = "unavailable"  # alle aus, aber nicht von uns pausiert
    else:
        res["state"] = "active"
    if res["state"] == "active" and _paused_by_tool and unavail:
        res["state"] = "partly"  # pausiert, aber nicht alle Entitaeten sind aus
    return res


def pause() -> dict[str, Any]:
    """Alle Modbus-Hubs in HA stoppen. Gibt gestoppte und fehlgeschlagene Hubs zurueck."""
    stopped, failed = [], {}
    for hub in find_hubs():
        try:
            _call("POST", "/services/modbus/stop", {"hub": hub})
            stopped.append(hub)
        except RuntimeError as exc:
            failed[hub] = str(exc)
    if not stopped:
        raise RuntimeError("Kein Modbus-Hub konnte gestoppt werden: " + "; ".join(f"{h}: {m}" for h, m in failed.items()))
    _set_paused(True)
    return {"stopped": stopped, "failed": failed}


def resume() -> None:
    _call("POST", "/services/modbus/reload", {}, timeout=60)
    _set_paused(False)
