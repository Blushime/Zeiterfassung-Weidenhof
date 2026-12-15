from datetime import datetime

from app.extensions import db
from app.models import Abrechnungszeitraum, TimeEntry, User
from app.utils import monat_saldo_minuten, saldo_minuten


def _period(app, jahr, monat, soll=None, status="offen"):
    with app.app_context():
        p = Abrechnungszeitraum.query.filter_by(jahr=jahr, monat=monat).first()
        if p is None:
            p = Abrechnungszeitraum(jahr=jahr, monat=monat, status=status, soll_stunden=soll)
            db.session.add(p)
        else:
            p.soll_stunden = soll
            p.status = status
        db.session.commit()


def _entry(app, worker, jahr, monat, dauer):
    with app.app_context():
        db.session.add(TimeEntry(user_id=worker, start=datetime(jahr, monat, 2, 8, 0),
                                 ende=datetime(jahr, monat, 2, 8, 0).replace(hour=16),
                                 dauer_minuten=dauer, kategorie="Allgemein", quelle="manuell"))
        db.session.commit()


def test_anfangsbestand_beeinflusst_saldo(app, worker):
    _period(app, 2026, 9, soll=160.0)
    _entry(app, worker, 2026, 9, dauer=9600)  # Ist = 160 h = Soll -> Monat 0
    with app.app_context():
        u = db.session.get(User, worker)
        u.anfangsbestand_minuten = -600  # -10 h Vortrag
        db.session.commit()
        db.session.refresh(u)
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        assert monat_saldo_minuten(u, p) == 0
        assert saldo_minuten(u, p) == -600  # kumuliert inkl. Anfangsbestand


def test_saldo_kumuliert_ueber_monate(app, worker):
    _period(app, 2026, 8, soll=160.0)
    _period(app, 2026, 9, soll=160.0)
    _entry(app, worker, 2026, 8, dauer=9600 + 600)   # Aug: +10 h
    _entry(app, worker, 2026, 9, dauer=9600 - 1200)   # Sep: -20 h
    with app.app_context():
        u = db.session.get(User, worker)
        p9 = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        assert saldo_minuten(u, p9) == 600 - 1200  # kumuliert Aug+Sep


def test_zeitkonto_seite_und_anfangsbestand_route(client, admin_user, worker, app):
    _period(app, 2026, 9, soll=160.0)
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    r = client.get("/admin/zeitkonto")
    assert r.status_code == 200 and "Zeitkonto" in r.get_data(as_text=True)
    r = client.get(f"/admin/zeitkonto?user_id={worker}")
    assert r.status_code == 200 and "Max Mustermann" in r.get_data(as_text=True)
    # Anfangsbestand setzen (negativ)
    client.post(f"/admin/zeitkonto/{worker}/anfangsbestand", data={"anfangsbestand": "-12,5"}, follow_redirects=True)
    with app.app_context():
        u = db.session.get(User, worker)
        assert u.anfangsbestand_minuten == -750
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        # kumuliert = Anfangsbestand + Monats-Saldo (hier: Ist 0 - Soll 160 h)
        assert saldo_minuten(u, p) == -750 + monat_saldo_minuten(u, p) == -750 - 9600
    # Mitarbeiter-Formular enthält das Feld
    r = client.get(f"/admin/users/{worker}/edit")
    assert r.status_code == 200 and 'name="anfangsbestand"' in r.get_data(as_text=True)


def test_worker_403_zeitkonto(client, worker, app):
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    assert client.get("/admin/zeitkonto").status_code == 403
    assert client.post(f"/admin/zeitkonto/{worker}/anfangsbestand", data={"anfangsbestand": "5"}).status_code == 403


def test_dashboard_zeigt_vormonat(client, worker, app):
    """Mitarbeiter-Dashboard (Startseite) zeigt standardmäßig den LETZTEN Monat."""
    from datetime import date, datetime, timedelta
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=8, status="abgerechnet", soll_stunden=160))
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=160))
        db.session.commit()
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    r = client.get("/")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    now = datetime.now()
    prev = date(now.year, now.month, 1) - timedelta(days=1)
    assert f"Stand: <strong>{prev.year}-{prev.month:02d}</strong>" in body  # Default = Vormonat
    # explizit anderer Monat wählbar
    r = client.get("/")
    assert r.status_code == 200
    r = client.get("/?jahr=2026&monat=9")
    assert "Stand: <strong>2026-09</strong>" in r.get_data(as_text=True)


def test_urlaub_beeinflusst_zeitkonto(app, worker):
    """Genehmigter Urlaub mindert effektiv das Soll: Saldo steigt um die Urlaubsstunden."""
    from datetime import date
    from app.models import Urlaubsantrag
    from app.utils import urlaub_minuten_in_period

    with app.app_context():
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        if p is None:
            p = Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=160)
            db.session.add(p)
            db.session.commit()
        u = db.session.get(User, worker)
        # 5 Werktage Urlaub (Mo-Fr 07.-11.09.2026), genehmigt
        db.session.add(Urlaubsantrag(user_id=worker, von=date(2026, 9, 7), bis=date(2026, 9, 11),
                                     tage=5, status="genehmigt"))
        # nur beantragt -> zählt nicht
        db.session.add(Urlaubsantrag(user_id=worker, von=date(2026, 9, 14), bis=date(2026, 9, 18),
                                     tage=5, status="beantragt"))
        db.session.commit()
        assert urlaub_minuten_in_period(u, p) == 5 * 8 * 60
        # Saldo enthält den Urlaub: ohne Einträge Ist=0, Ausgezahlt-Default=Soll=160h -> -160h + 40h = -120h
        assert saldo_minuten(u, p) == -160 * 60 + 5 * 8 * 60
        # Abwesenheit Typ Urlaub (manuell) zählt mit, doppelte Tage nur einmal
        db.session.add(__import__("app.models", fromlist=["Abwesenheit"]).Abwesenheit(
            user_id=worker, datum=date(2026, 9, 7), typ="Urlaub", quelle="manuell"))
        db.session.add(__import__("app.models", fromlist=["Abwesenheit"]).Abwesenheit(
            user_id=worker, datum=date(2026, 9, 21), typ="Urlaub", quelle="manuell"))
        db.session.commit()
        assert urlaub_minuten_in_period(u, p) == 6 * 8 * 60  # 07.09. doppelt -> nur einmal
        # Modus Auszahlung -> Urlaub zählt nicht fürs Zeitkonto
        u.urlaub_modus = "auszahlung"
        db.session.commit()
        assert urlaub_minuten_in_period(u, p) == 0


def test_krank_zeitkonto_und_lohnliste_override(app, worker, admin_user):
    """Krankheitstage sind zeitkonto-neutral (nur Modus konto); Lohnlisten-Override wirkt."""
    from datetime import date
    from app.models import Abwesenheit, LohnlisteRow, Urlaubsantrag
    from app.utils import krank_tage_in_period, neutral_minuten_in_period, saldo_minuten

    with app.app_context():
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        if p is None:
            p = Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=160)
            db.session.add(p)
            db.session.commit()
        u = db.session.get(User, worker)
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 7), typ="Krank", quelle="manuell"))
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 8), typ="Krank", quelle="manuell"))
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 9), typ="Urlaub", quelle="manuell"))
        db.session.commit()
        assert krank_tage_in_period(u, p) == 2
        # 2 Krank + 1 Urlaub = 3 Tage * 8h = 24h neutral; Ist=0, Ausgezahlt-Default=Soll=160h
        assert neutral_minuten_in_period(u, p) == 3 * 8 * 60
        assert saldo_minuten(u, p) == -160 * 60 + 3 * 8 * 60
        # Admin-Override in der Lohnliste: Urlaub 1 Tag, Krank 0 -> neutral = 8h
        db.session.add(LohnlisteRow(period_id=p.id, user_id=worker, auszahl_stunden=160.0,
                                    urlaub_tage_override=1.0, krank_tage_override=0.0))
        db.session.commit()
        assert neutral_minuten_in_period(u, p) == 1 * 8 * 60
        # Modus Auszahlung (Minijobber) -> krank zählt nicht
        u.urlaub_modus = "auszahlung"
        db.session.commit()
        assert neutral_minuten_in_period(u, p) == 0


def test_zeitkonto_seite_zeigt_urlaub_krank_spalten(client, admin_user, worker, app):
    """Monatsbewegungen zeigen eigene Spalten für Urlaub- und Krank-Stunden."""
    from datetime import date
    from app.models import Abwesenheit, Urlaubsantrag
    with app.app_context():
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        if p is None:
            p = Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=160)
            db.session.add(p)
            db.session.commit()
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 7), typ="Krank", quelle="manuell"))
        db.session.add(Urlaubsantrag(user_id=worker, von=date(2026, 9, 8), bis=date(2026, 9, 8), tage=1, status="genehmigt"))
        db.session.commit()
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    body = client.get(f"/admin/zeitkonto?user_id={worker}").get_data(as_text=True)
    assert "Urlaub (h)" in body and "Krank (h)" in body
    assert "08:00" in body  # 1 Urlaubstag und 1 Kranktag à 8 h
    assert "zeitkonto-neutral" in body
