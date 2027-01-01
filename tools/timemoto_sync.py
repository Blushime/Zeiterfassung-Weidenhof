#!/usr/bin/env python3
r"""timemoto_sync.py — automatischer Export-Upload von der Stempeluhr (TimeMoto) in die Zeiterfassung-App.

Zwei Modi:

1) Ordner-Modus (empfohlen, robust — kein Login nötig):
   Du exportierst 1x täglich im TimeMoto Cloud die XLS („Berichte" -> XLS) in einen Ordner,
   z. B. C:\Zeitimport\neu\ . Das Skript (per Windows Aufgabenplanung alle 15 Min. oder 1x täglich)
   lädt jede neue .xlsx an die App hoch und verschiebt sie nach C:\Zeitimport\erledigt\ .

   Aufruf:  python tools\timemoto_sync.py --mode folder
   Config:  Umgebungsvariablen APP_URL, IMPORT_SECRET, WATCH_DIR (siehe unten) oder config.ini daneben.

2) Cloud-Modus (vollautomatisch, meldet sich an):
   Meldet sich mit deinem TimeMoto-Cloud-Login an (auth.timemoto.com), lädt den Bericht
   für den Vortag als XLS und pusht ihn. Achtung: Endpunkte können sich ändern —
   einmal im Browser die Report-Export-URL kopieren (TM_REPORT_URL) und in config.ini eintragen.

   Aufruf:  python tools\timemoto_sync.py --mode cloud

Config (config.ini neben dem Skript oder Umgebungsvariablen):
    APP_URL        = http://127.0.0.1:5000        # Adresse der Zeiterfassung-App
    IMPORT_SECRET  = <flask --app run.py import-secret>
    WATCH_DIR      = C:\Zeitimport\neu
    DONE_DIR       = C:\Zeitimport\erledigt
    TM_EMAIL       = ...   # nur Cloud-Modus
    TM_PASSWORD    = ...   # nur Cloud-Modus
    TM_REPORT_URL  = https://cloud.timemoto.com/.../report?....xlsx   # nur Cloud-Modus
"""

import argparse
import configparser
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

try:
    import requests
except ImportError:
    import sys
    sys.exit("Modul 'requests' fehlt -> bitte im Projekt-Venv installieren:  pip install -r requirements.txt")

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "config.ini"
LOG_FILE = HERE / "timemoto_sync.log"


def fill_report_url(template: str, d) -> str:
    """Platzhalter {from}/{to}/{date} (YYYY-MM-DD) in der Report-URL ersetzen."""
    iso = d.isoformat()
    return template.replace("{from}", iso).replace("{to}", iso).replace("{date}", iso)


def looks_like_xlsx(data: bytes) -> bool:
    """Sanity-Check: XLSX ist ein ZIP (PK\x03\x04) und nicht zu klein."""
    return len(data) > 1000 and data[:4] == b"PK\x03\x04"


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_config():
    cfg = {
        "APP_URL": os.environ.get("APP_URL", "http://127.0.0.1:5000"),
        "IMPORT_SECRET": os.environ.get("IMPORT_SECRET", ""),
        "WATCH_DIR": os.environ.get("WATCH_DIR", str(HERE / "neu")),
        "DONE_DIR": os.environ.get("DONE_DIR", str(HERE / "erledigt")),
        "TM_EMAIL": os.environ.get("TM_EMAIL", ""),
        "TM_PASSWORD": os.environ.get("TM_PASSWORD", ""),
        "TM_REPORT_URL": os.environ.get("TM_REPORT_URL", ""),
        "TM_LOGIN_URL": os.environ.get("TM_LOGIN_URL", ""),
        "TM_AUTH_HEADER": os.environ.get("TM_AUTH_HEADER", ""),  # z. B. "Bearer eyJ..." aus F12 (kann ablaufen!)
    }
    if CONFIG_FILE.exists():
        ini = configparser.ConfigParser()
        ini.read(CONFIG_FILE, encoding="utf-8-sig")  # BOM-sicher (PowerShell Set-Content UTF8 schreibt BOM)
        for k in cfg:
            if ini.has_option("timemoto", k):
                cfg[k] = ini.get("timemoto", k)
    return cfg


def upload(app_url, secret, path: Path):
    """Lädt eine XLSX an die App. Liefert (ok, response-json)."""
    with open(path, "rb") as f:
        r = requests.post(
            f"{app_url.rstrip('/')}/api/import/stempeluhr",
            headers={"X-Import-Secret": secret},
            files={"file": (path.name, f)},
            timeout=60,
        )
    try:
        return r.status_code == 200, r.json()
    except ValueError:
        return False, {"error": r.text[:200]}


def run_folder(cfg):
    """Alle neuen XLSX im WATCH_DIR hochladen und nach DONE_DIR verschieben."""
    watch = Path(cfg["WATCH_DIR"])
    done = Path(cfg["DONE_DIR"])
    watch.mkdir(parents=True, exist_ok=True)
    done.mkdir(parents=True, exist_ok=True)
    if not cfg["IMPORT_SECRET"]:
        log("FEHLER: IMPORT_SECRET fehlt (config.ini oder Umgebungsvariable)")
        return 1
    n = 0
    for p in sorted(watch.glob("*.xlsx")) + sorted(watch.glob("*.xlsm")):
        ok, resp = upload(cfg["APP_URL"], cfg["IMPORT_SECRET"], p)
        if ok:
            ziel = done / p.name
            if ziel.exists():
                ziel = done / f"{p.stem}_{int(time.time())}{p.suffix}"
            p.replace(ziel)
            log(f"OK  {p.name} -> hochgeladen {resp}")
            n += 1
        else:
            log(f"FEHLER {p.name}: {resp}")
    if n == 0:
        log("keine neuen Dateien")
    return 0


LOGIN_CANDIDATES = [
    "https://auth-eu.timemoto.com/Account/Login",   # EU (cloud-eu) — zuerst versuchen
    "https://auth.timemoto.com/Account/Login",
    "https://www1.timemoto.com/en-us/login",
    "https://cloud.timemoto.com/login",
    "https://cloud-us.timemoto.com/login",
]


def _extract_token(html: str) -> str:
    marker = 'name="__RequestVerificationToken"'
    if marker in html:
        return html.split(marker, 1)[1].split('value="', 1)[1].split('"', 1)[0]
    return ""


def _login(s, cfg):
    """Bei TimeMoto Cloud anmelden. Liefert (ok, debug-info)."""
    urls = [cfg.get("TM_LOGIN_URL")] if cfg.get("TM_LOGIN_URL") else LOGIN_CANDIDATES
    for login_url in urls:
        try:
            page = s.get(login_url, timeout=30)
        except requests.RequestException as e:
            log(f"Login-Seite {login_url} nicht erreichbar: {e}")
            continue
        token = _extract_token(page.text)
        for fields in ({"Email": cfg["TM_EMAIL"], "Password": cfg["TM_PASSWORD"]},
                       {"Input.Email": cfg["TM_EMAIL"], "Input.Password": cfg["TM_PASSWORD"], "Input.RememberMe": "false"},
                       {"email": cfg["TM_EMAIL"], "password": cfg["TM_PASSWORD"]}):
            data = dict(fields)
            if token:
                data["__RequestVerificationToken"] = token
            r = s.post(login_url, data=data, timeout=30, allow_redirects=True)
            url_now = r.url.lower()
            failed = url_now.rstrip("/").endswith(("login", "/account/login")) or "invalid" in r.text[:3000].lower()
            if not failed and "password" not in r.text[:3000].lower():
                log(f"Login ok ({cfg['TM_EMAIL']}) via {login_url} -> {r.url}")
                return True, r.url
            log(f"Login via {login_url} fehlgeschlagen (HTTP {r.status_code}, url={r.url}, invalid={'invalid' in r.text[:3000].lower()})")
    return False, "alle Login-Endpunkte fehlgeschlagen"


def run_cloud(cfg, ziel_datum=None, dry_run=False):
    """Vollautomatisch: bei TimeMoto Cloud anmelden, Bericht laden (default: Vortag), hochladen."""
    if not (cfg["TM_EMAIL"] and cfg["TM_PASSWORD"] and cfg["TM_REPORT_URL"]):
        log("FEHLER: TM_EMAIL/TM_PASSWORD/TM_REPORT_URL fehlen (tools/config.ini) — siehe Docstring")
        return 1
    ziel = ziel_datum or (date.today() - timedelta(days=1))
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) timemoto-sync/1.0"})
    if any(x in cfg["TM_PASSWORD"].upper() for x in ("HIER", "PASSWORT", "PLACEHOLDER", "TODO")) or not cfg["TM_PASSWORD"]:
        log(r"WARNUNG: TM_PASSWORD sieht nach Platzhalter aus — in tools\config.ini das echte TimeMoto-Passwort eintragen!")
    ok, info = _login(s, cfg)
    if not ok:
        log(f"FEHLER: TimeMoto-Login fehlgeschlagen ({info})")
        log("       -> Cloud-Login (SPA/Token/2FA) ist per Skript unzuverlässig — für den täglichen Betrieb bitte ORDNER-MODUS nutzen: --mode folder")
        return 1
    # 2) Bericht laden (URL aus config.ini, Platzhalter {from}/{to}/{date} = ziel_datum)
    url = fill_report_url(cfg["TM_REPORT_URL"], ziel)
    headers = {}
    if cfg.get("TM_AUTH_HEADER"):
        headers["Authorization"] = cfg["TM_AUTH_HEADER"]  # Bearer-Token aus F12 (kann ablaufen)
    try:
        # Export-Endpunkte sind meist POST (405 bei GET) — zuerst POST, dann GET als Fallback
        rep = s.post(url, timeout=60, headers=headers)
        if rep.status_code == 405:
            rep = s.get(url, timeout=60, headers=headers)
    except requests.RequestException as e:
        log(f"FEHLER: Bericht nicht ladbar ({e}) — TM_REPORT_URL prüfen")
        return 1
    if rep.status_code != 200 or not looks_like_xlsx(rep.content):
        log(f"FEHLER: Bericht {ziel} nicht ladbar (HTTP {rep.status_code}, {len(rep.content)} Bytes, xlsx={looks_like_xlsx(rep.content)}, url={rep.url})")
        log("       -> TM_REPORT_URL prüfen: Browser -> F12 -> Netzwerk -> exporttimereport -> Request-URL kopieren")
        if rep.status_code in (401, 403):
            log("       -> 401/403: API braucht Bearer-Token. Token holen: F12 -> exporttimereport -> Kopfzeilen -> 'authorization: Bearer ...'")
            log("          -> in config.ini als TM_AUTH_HEADER = Bearer ... eintragen (läuft ab! Für Dauerbetrieb: Ordner-Modus nutzen)")
        return 1
    watch = Path(cfg["WATCH_DIR"])
    watch.mkdir(parents=True, exist_ok=True)
    p = watch / f"Zeitbericht_{ziel.isoformat()}.xlsx"
    p.write_bytes(rep.content)
    log(f"Bericht {ziel} geladen ({len(rep.content)} Bytes) -> {p.name}")
    if dry_run:
        log("dry-run: nicht hochgeladen")
        return 0
    return run_folder(cfg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["folder", "cloud"], default="folder")
    ap.add_argument("--once", action="store_true", help="nur einmal laufen (sonst alle 15 Min. schleifen)")
    ap.add_argument("--date", default=None, help="Cloud-Modus: Datum YYYY-MM-DD (Default: gestern)")
    ap.add_argument("--dry-run", action="store_true", help="Cloud-Modus: nur Login+Download testen, nicht hochladen")
    args = ap.parse_args()
    cfg = load_config()
    if args.mode == "cloud":
        ziel = date.fromisoformat(args.date) if args.date else None
        return run_cloud(cfg, ziel_datum=ziel, dry_run=args.dry_run)
    if args.once:
        return run_folder(cfg)
    while True:
        run_folder(cfg)
        time.sleep(900)


if __name__ == "__main__":
    sys.exit(main())
