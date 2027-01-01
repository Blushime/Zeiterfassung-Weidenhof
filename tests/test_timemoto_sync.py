import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import tools.timemoto_sync as ts


def test_folder_mode_uploads_and_moves(tmp_path):
    """Ordner-Modus: neue xlsx wird hochgeladen und nach done/ verschoben; Duplikat wird trotzdem nur 1x verarbeitet."""
    watch = tmp_path / "neu"
    done = tmp_path / "erledigt"
    watch.mkdir()
    (watch / "Zeitbericht 2026-01-05.xlsx").write_bytes(b"PK\x03\x04 fake")

    received = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            received.append((self.headers.get("X-Import-Secret"), body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok", "importiert": 2, "doppelt": 0}).encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = {"APP_URL": f"http://127.0.0.1:{srv.server_port}", "IMPORT_SECRET": "s3cret",
           "WATCH_DIR": str(watch), "DONE_DIR": str(done)}
    rc = ts.run_folder(cfg)
    srv.shutdown()
    assert rc == 0
    assert len(received) == 1 and received[0][0] == "s3cret"
    assert not list(watch.glob("*.xlsx")) and len(list(done.glob("*.xlsx"))) == 1
    # zweiter Lauf: nichts mehr zu tun
    assert ts.run_folder(cfg) == 0 and len(received) == 1


def test_cloud_url_platzhalter_und_xlsx_check():
    from datetime import date
    import tools.timemoto_sync as ts
    assert ts.fill_report_url("https://x/report?from={from}&to={to}", date(2026, 1, 5)) == \
        "https://x/report?from=2026-01-05&to=2026-01-05"
    assert ts.looks_like_xlsx(b"PK\x03\x04" + b"x" * 2000)
    assert not ts.looks_like_xlsx(b"<html>login</html>")
    assert not ts.looks_like_xlsx(b"PK\x03\x04")


def test_login_token_extraktion():
    import tools.timemoto_sync as ts
    html = '<input name="__RequestVerificationToken" type="hidden" value="ABC123" />'
    assert ts._extract_token(html) == "ABC123"
    assert ts._extract_token("<html>kein token</html>") == ""


def test_config_ini_mit_bom(tmp_path, monkeypatch):
    """config.ini mit UTF-8-BOM (PowerShell Set-Content -Encoding UTF8) muss lesbar sein."""
    import tools.timemoto_sync as ts
    p = tmp_path / "config.ini"
    p.write_bytes("\ufeff[timemoto]\nIMPORT_SECRET = abc\n".encode("utf-8"))
    monkeypatch.setattr(ts, "CONFIG_FILE", p)
    cfg = ts.load_config()
    assert cfg["IMPORT_SECRET"] == "abc"
