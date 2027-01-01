import io
import openpyxl
import pytest

from app.extensions import db
from app.models import Setting, TimeEntry, User


def _secret(app):
    with app.app_context():
        s = Setting.query.filter_by(key="import_api_secret").first()
        if not s:
            s = Setting(key="import_api_secret", value="testsecret123")
            db.session.add(s)
            db.session.commit()
        return s.value


def _xlsx_bytes():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Zeitbericht"
    ws.append(["Vorname", "Nachname", "Datum", "Hinein", "In Origin", "Hinaus", "Out Origin", "Dauer",
               "Projekt", "Mitarbeiternummer", "Zweite Mitarbeiternr.", "Geplant", "Gearbeitete Stunden",
               "Geplante Pause", "Pause", "Saldo", "Abwesenheit", "Remarks", "Buchungsstandort", "Department", "Comments"])
    ws.append(["Max", "Mustermann", "01-09-2026", "08:00", "RFID", "16:30", "RFID", "08:30", "", None, "82",
               "flex", "08:30", "00:00", "00:30", "flex", "00:00", "", "Weidenhof GmbH", "Feste", ""])
    b = io.BytesIO()
    wb.save(b)
    b.seek(0)
    return b


def test_api_import_stempeluhr(client, app, admin_user, worker):
    secret = _secret(app)
    r = client.post("/api/import/stempeluhr",
                    data={"file": (_xlsx_bytes(), "Zeitbericht.xlsx")},
                    headers={"X-Import-Secret": secret},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    j = r.get_json()
    assert j["status"] in ("ok", "mit_fehlern") and j["importiert"] >= 1
    with app.app_context():
        assert TimeEntry.query.filter_by(user_id=worker, quelle="stempeluhr").count() >= 1
    # falsches Secret -> 403
    r = client.post("/api/import/stempeluhr",
                    data={"file": (_xlsx_bytes(), "x.xlsx")},
                    headers={"X-Import-Secret": "falsch"},
                    content_type="multipart/form-data")
    assert r.status_code == 403


def test_api_webhook_timemoto_komment_gehen(client, app, admin_user, worker):
    secret = _secret(app)
    h = {"X-Import-Secret": secret, "Content-Type": "application/json"}
    r = client.post("/api/webhooks/timemoto",
                    json={"personalnummer": "82", "timestamp": "2026-10-05T08:00:00", "type": "in"}, headers=h)
    assert r.status_code == 200 and r.get_json()["action"] == "in"
    r = client.post("/api/webhooks/timemoto",
                    json={"personalnummer": "82", "timestamp": "2026-10-05T17:00:00", "type": "out"}, headers=h)
    assert r.status_code == 200
    j = r.get_json()
    assert j["action"] == "out" and j["dauer_minuten"] == 9 * 60 - 30  # 9h brutto -> 30 min Pause
    with app.app_context():
        e = TimeEntry.query.filter_by(user_id=worker, quelle="stempeluhr").order_by(TimeEntry.id.desc()).first()
        assert e.ende is not None and e.pause_minuten == 30 and e.origin == "timemoto-webhook"
    # unbekannte PN -> 422; falsches Secret -> 403
    assert client.post("/api/webhooks/timemoto", json={"personalnummer": "999", "timestamp": "2026-10-05T08:00:00", "type": "in"}, headers=h).status_code == 422
    assert client.post("/api/webhooks/timemoto", json={"personalnummer": "82", "timestamp": "2026-10-06T08:00:00", "type": "in"}, headers={"X-Import-Secret": "x"}).status_code == 403
