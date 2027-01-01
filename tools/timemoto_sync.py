#!/usr/bin/env python3
"""timemoto_sync.py — automatischer Export-Upload von der Stempeluhr (TimeMoto) in die Zeiterfassung-App.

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

import requests

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "config.ini"
LOG_FILE = HERE / "timemoto_sync.log"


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
    }
    if CONFIG_FILE.exists():
        ini = configparser.ConfigParser()
        ini.read(CONFIG_FILE)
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


def run_cloud(cfg):
    """Vollautomatisch: bei TimeMoto Cloud anmelden, Vortags-Bericht als XLS laden, hochladen."""
    if not (cfg["TM_EMAIL"] and cfg["TM_PASSWORD"] and cfg["TM_REPORT_URL"]):
        log("FEHLER: TM_EMAIL/TM_PASSWORD/TM_REPORT_URL fehlen (nur Cloud-Modus) — siehe Docstring")
        return 1
    s = requests.Session()
    # Login-Seite laden (Verification-Token mitnehmen)
    login_page = s.get("https://auth.timemoto.com/Account/Login", timeout=30)
    token = ""
    if "__RequestVerificationToken" in login_page.text:
        token = login_page.text.split('name="__RequestVerificationToken" type="hidden" value="')[1].split('"')[0]
    r = s.post(
        "https://auth.timemoto.com/Account/Login",
        data={"Email": cfg["TM_EMAIL"], "Password": cfg["TM_PASSWORD"], "__RequestVerificationToken": token},
        timeout=30,
        allow_redirects=True,
    )
    if "Sign out" not in r.text and "Logout" not in r.text and r.url.endswith("Login"):
        log("FEHLER: TimeMoto-Login fehlgeschlagen (E-Mail/Passwort prüfen)")
        return 1
    # Bericht Vortag laden (URL ggf. anpassen — einmal im Browser kopieren)
    gestern = (date.today() - timedelta(days=1)).isoformat()
    url = cfg["TM_REPORT_URL"].replace("{date}", gestern)
    rep = s.get(url, timeout=60)
    if rep.status_code != 200 or len(rep.content) < 1000:
        log(f"FEHLER: Bericht konnte nicht geladen werden (HTTP {rep.status_code}, {len(rep.content)} Bytes) — TM_REPORT_URL prüfen")
        return 1
    watch = Path(cfg["WATCH_DIR"])
    watch.mkdir(parents=True, exist_ok=True)
    p = watch / f"Zeitbericht_{gestern}.xlsx"
    p.write_bytes(rep.content)
    log(f"Bericht {gestern} geladen ({len(rep.content)} Bytes) -> {p.name}")
    return run_folder(cfg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["folder", "cloud"], default="folder")
    ap.add_argument("--once", action="store_true", help="nur einmal laufen (sonst alle 15 Min. schleifen)")
    args = ap.parse_args()
    cfg = load_config()
    if args.mode == "cloud":
        return run_cloud(cfg)
    if args.once:
        return run_folder(cfg)
    while True:
        run_folder(cfg)
        time.sleep(900)


if __name__ == "__main__":
    sys.exit(main())
