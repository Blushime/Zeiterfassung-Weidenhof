from datetime import datetime

from sqlalchemy import inspect

from app.extensions import db
from app.models import Abrechnungszeitraum, LohnlisteRow, TimeEntry, User
from app.utils import auszahl_default_minuten, auszahl_minuten, ist_minuten, saldo_minuten, soll_minuten


def _setup(app, worker, soll=160.0, dauer=9600, hat_soll=True):
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=soll))
        u = db.session.get(User, worker)
        u.hat_soll = hat_soll
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 9, 1, 8, 0),
                                 ende=datetime(2026, 9, 1, 8, 0).replace(hour=8) if False else datetime(2026, 9, 2, 0, 0),
                                 dauer_minuten=dauer, kategorie="Allgemein", quelle="manuell"))
        db.session.commit()


def test_minijobber_default_1_20_mit_grenze(app, worker):
    """Minijobber: Default-Auszahlung = Ist gedeckelt auf Minijob-Grenze (556/20 = 27,8 h); Rest -> Zeitkonto."""
    _setup(app, worker, dauer=40 * 60, hat_soll=False)  # 40 h Ist
    with app.app_context():
        u = db.session.get(User, worker)
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        ist = ist_minuten(worker, p)
        assert ist == 2400
        default = auszahl_default_minuten(u, p, ist)
        assert default == int(round(27.8 * 60))  # 556 EUR / 20 EUR = 27,8 h Cap
        # ohne Lohnlisten-Eintrag greift der Default (Cap): Saldo = Ist - Cap = Überstunden ins Zeitkonto
        assert auszahl_minuten(u, p) == default
        assert saldo_minuten(u, p) == 2400 - default
        # expliziter Eintrag 0 -> Saldo = Ist (nichts ausgezahlt)
        db.session.add(LohnlisteRow(period_id=p.id, user_id=worker, auszahl_stunden=0.0))
        db.session.commit()
        assert auszahl_minuten(u, p) == 0
        assert saldo_minuten(u, p) == 2400


def test_saldo_mit_auszahlung(app, worker):
    """Lohnlisten-Eintrag beeinflusst das Zeitkonto: Saldo = Ist - max(Soll, Ausgezahlt)."""
    _setup(app, worker, soll=160.0, dauer=9600)  # Ist = Soll = 160 h
    with app.app_context():
        u = db.session.get(User, worker)
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        assert saldo_minuten(u, p) == 0  # ohne Auszahlung: Ist - Soll
        db.session.add(LohnlisteRow(period_id=p.id, user_id=worker, auszahl_stunden=170.0))
        db.session.commit()
        assert auszahl_minuten(u, p) == 170 * 60
        assert saldo_minuten(u, p) == 9600 - 10200  # 170 h ausgezahlt -> -10 h Saldo


def test_lohnliste_save_und_defaults(client, admin_user, worker, app):
    _setup(app, worker, soll=160.0, dauer=9600)
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    # Defaults berechnen -> Soll als Auszahlung
    client.post("/admin/lohnliste?jahr=2026&monat=9", data={"action": "defaults"}, follow_redirects=True)
    with app.app_context():
        row = LohnlisteRow.query.join(Abrechnungszeitraum, LohnlisteRow.period_id == Abrechnungszeitraum.id)\
            .filter(Abrechnungszeitraum.jahr == 2026, Abrechnungszeitraum.monat == 9, LohnlisteRow.user_id == worker).first()
        assert row is not None and row.auszahl_stunden == 160.0
    # händisch ändern
    client.post("/admin/lohnliste?jahr=2026&monat=9", data={"action": "save", f"auszahl_{worker}": "172,5", f"bem_{worker}": "Sonderzahlung"}, follow_redirects=True)
    with app.app_context():
        row = LohnlisteRow.query.filter_by(user_id=worker).first()
        assert row.auszahl_stunden == 172.5 and row.bemerkung == "Sonderzahlung"
        u = db.session.get(User, worker)
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        assert saldo_minuten(u, p) == 9600 - int(172.5 * 60)


def test_lohnliste_gesperrt_blockiert(client, admin_user, worker, app):
    _setup(app, worker)
    with app.app_context():
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        p.status = "gesperrt"
        db.session.commit()
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    client.post("/admin/lohnliste?jahr=2026&monat=9", data={"action": "save", f"auszahl_{worker}": "100"}, follow_redirects=True)
    with app.app_context():
        assert LohnlisteRow.query.filter_by(user_id=worker).first() is None or \
            LohnlisteRow.query.filter_by(user_id=worker).first().auszahl_stunden == 0.0


def test_dashboard_und_export(client, admin_user, worker, app):
    _setup(app, worker)
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    r = client.get("/admin/dashboard?jahr=2026&monat=9")
    assert r.status_code == 200 and "Max Mustermann" in r.get_data(as_text=True)
    r = client.get("/admin/lohnliste?jahr=2026&monat=9")
    assert r.status_code == 200 and "Lohnliste" in r.get_data(as_text=True)
    client.post("/admin/lohnliste?jahr=2026&monat=9", data={"action": "save", f"auszahl_{worker}": "160"}, follow_redirects=True)
    r = client.get("/admin/lohnliste/export?jahr=2026&monat=9")
    assert r.status_code == 200 and r.mimetype.startswith("text/csv")
    # Default: absolute Minuten
    assert "Auszahlungsminuten" in r.get_data(as_text=True) and "9600" in r.get_data(as_text=True)


def test_worker_403(client, worker, app):
    _setup(app, worker)
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    assert client.get("/admin/dashboard").status_code == 403
    assert client.get("/admin/lohnliste").status_code == 403
    assert client.get("/admin/lohnliste/export").status_code == 403


def test_migration_lohnliste(app):
    with app.app_context():
        tables = inspect(db.engine).get_table_names()
    assert "lohnliste" in tables


def test_lohnliste_urlaub_krank_spalten_und_save(client, admin_user, worker, app):
    from datetime import date
    from app.models import Abwesenheit
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=160))
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 7), typ="Krank", quelle="manuell"))
        db.session.commit()
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    body = client.get("/admin/lohnliste?jahr=2026&monat=9").get_data(as_text=True)
    assert "Urlaub (Tage)" in body and "Krank (Tage)" in body and 'name="krank_2"' in body and 'value="1"' in body
    client.post("/admin/lohnliste?jahr=2026&monat=9", data={
        "action": "save", f"auszahl_{worker}": "160", f"urlaub_{worker}": "2", f"krank_{worker}": "", f"bem_{worker}": "",
    }, follow_redirects=True)
    with app.app_context():
        from app.models import LohnlisteRow
        row = LohnlisteRow.query.filter_by(user_id=worker).first()
        assert row.urlaub_tage_override == 2.0 and row.krank_tage_override is None


def test_auszahl_hhmm_eingabe_und_export_absolut(app, admin_user, worker, client):
    """Ausgezahlt-Stunden als HH:MM eingebbar (auch Dezimal); DATEV-CSV exportiert absolute Minuten."""
    from app.utils import parse_stunden
    assert parse_stunden("160:30") == 160.5
    assert parse_stunden("8:05") == 8 + 5 / 60
    assert parse_stunden("160,5") == 160.5
    assert parse_stunden("160") == 160.0
    try:
        parse_stunden("abc")
        assert False
    except ValueError:
        pass

    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=160))
        db.session.commit()
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    # HH:MM speichern
    client.post("/admin/lohnliste?jahr=2026&monat=9", data={"action": "save", f"auszahl_{worker}": "160:30"}, follow_redirects=True)
    with app.app_context():
        row = LohnlisteRow.query.filter_by(user_id=worker).first()
        assert abs(row.auszahl_stunden - 160.5) < 1e-9
    # Anzeige im Formular als HH:MM
    body = client.get("/admin/lohnliste?jahr=2026&monat=9").get_data(as_text=True)
    assert 'value="160:30"' in body
    # CSV-Export default: absolute Minuten
    r = client.get("/admin/lohnliste/export?jahr=2026&monat=9")
    csv_body = r.get_data(as_text=True)
    assert "Auszahlungsminuten" in csv_body and "9630" in csv_body
    # Einstellung Dezimalstunden -> CSV mit Dezimal
    from app.models import Setting
    with app.app_context():
        db.session.add(Setting(key="datev_lohnliste_einheit", value="dezimalstunden"))
        db.session.commit()
    r = client.get("/admin/lohnliste/export?jahr=2026&monat=9")
    csv_body = r.get_data(as_text=True)
    assert "Auszahlungsstunden" in csv_body and "160,50" in csv_body
