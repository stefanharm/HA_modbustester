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


# Was das Tool selbst zuletzt getan hat. HA-Neustart setzt das zurueck, deshalb
# wird zusaetzlich der echte Zustand der Entitaeten abgefragt.
_paused_by_tool = False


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
    return res


def pause() -> None:
    global _paused_by_tool
    _call("POST", "/services/modbus/stop", {"hub": HUB})
    _paused_by_tool = True


def resume() -> None:
    global _paused_by_tool
    _call("POST", "/services/modbus/reload", {}, timeout=60)
    _paused_by_tool = False
