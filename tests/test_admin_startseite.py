from datetime import datetime

from app.extensions import db
from app.models import TimeEntry


def test_admin_startseite_ist_admin_dashboard(client, admin_user, worker):
    # Admin/Chef: "/" leitet auf das Admin-Dashboard um
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    r = client.get("/")
    assert r.status_code == 302 and "/admin/dashboard" in r.headers["Location"]
    # Nav-Link "Dashboard" zeigt fürs Admin aufs Admin-Dashboard
    r = client.get("/admin/dashboard")
    assert r.status_code == 200 and 'href="/admin/dashboard"' in r.get_data(as_text=True)
    # Mitarbeiter: "/" bleibt persönliches Dashboard
    client.get("/logout")
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    r = client.get("/")
    assert r.status_code == 200 and "Hallo" in r.get_data(as_text=True) and "/admin/dashboard" not in r.headers.get("Location", "")


def test_kategorie_nur_fuer_admin_sichtbar(client, admin_user, worker, app):
    with app.app_context():
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 9, 1, 8, 0),
                                 ende=datetime(2026, 9, 1, 16, 0), dauer_minuten=480,
                                 kategorie="Projekt X", quelle="manuell"))
        db.session.commit()
    # Mitarbeiter sieht weder Kategorie noch Quelle (in Liste, Dashboard, Formular)
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    body = client.get("/entries?jahr=2026&monat=9").get_data(as_text=True)
    assert "Kategorie" not in body and "Quelle" not in body and "Projekt X" not in body and "manuell" not in body
    body = client.get("/").get_data(as_text=True)
    assert "Kategorie" not in body and "Quelle" not in body
    # Mitarbeiter kann Kategorie serverseitig nicht setzen
    client.post("/entries?jahr=2026&monat=9", data={
        "datum": "2026-09-02", "von": "08:00", "bis": "12:00", "kategorie": "Geheim", "bemerkung": "",
    }, follow_redirects=True)
    with app.app_context():
        e = TimeEntry.query.filter_by(user_id=worker, start=datetime(2026, 9, 2, 8, 0)).first()
        assert e is not None and e.kategorie == "Allgemein"
    # Admin sieht Kategorie überall und kann sie setzen
    client.get("/logout")
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    body = client.get("/admin/entries?jahr=2026&monat=9").get_data(as_text=True)
    assert "Kategorie" in body and "Quelle" in body and "Projekt X" in body
    client.post("/entries?jahr=2026&monat=9", data={
        "datum": "2026-09-03", "von": "08:00", "bis": "12:00", "kategorie": "Projekt Y", "bemerkung": "",
    }, follow_redirects=True)
    with app.app_context():
        e = TimeEntry.query.filter_by(user_id=admin_user, start=datetime(2026, 9, 3, 8, 0)).first()
        assert e is not None and e.kategorie == "Projekt Y"


def test_minijobber_sehen_urlaub_kachel_nicht(client, worker, app):
    """Urlaubsmodus 'auszahlung' (Zwölftel/Minijobber): Urlaub-Kachel auf dem Dashboard ausgeblendet."""
    from app.models import User
    with app.app_context():
        u = db.session.get(User, worker)
        u.urlaub_modus = "auszahlung"
        db.session.commit()
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    body = client.get("/").get_data(as_text=True)
    assert "Resturlaub" not in body and "Urlaub beantragen" not in body
    # Modus "konto" -> Kachel da (neu einloggen, damit current_user frisch geladen wird)
    with app.app_context():
        u = db.session.get(User, worker)
        u.urlaub_modus = "konto"
        db.session.commit()
        db.session.remove()
    client.get("/logout")
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    body = client.get("/").get_data(as_text=True)
    assert "Resturlaub" in body


def test_pause_spalte_nur_in_admin_ansicht(client, admin_user, worker, app):
    """Pause-Spalte nur in Admin-Ansichten (Buchungen + Stände), nicht beim Mitarbeiter."""
    from datetime import datetime
    with app.app_context():
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 10, 6, 8, 0),
                                 ende=datetime(2026, 10, 6, 16, 51), dauer_minuten=8 * 60 + 21,
                                 pause_minuten=30, kategorie="Allgemein", quelle="stempeluhr"))
        db.session.commit()
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    body = client.get("/admin/entries?jahr=2026&monat=10").get_data(as_text=True)
    assert "Pause" in body and "00:30" in body and "08:21" in body
    body = client.get(f"/admin/mitarbeiter/{worker}?jahr=2026&monat=10").get_data(as_text=True)
    assert "Pause" in body and "00:30" in body
    # Mitarbeiter sieht keine Pause-Spalte
    client.get("/logout")
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    body = client.get("/entries?jahr=2026&monat=10").get_data(as_text=True)
    assert "Pause" not in body


def test_admin_entry_delete(client, admin_user, worker, app):
    """Admin kann Zeiteinträge löschen; gesperrte Zeiträume geschützt; Mitarbeiter 403."""
    from datetime import datetime
    from app.models import Abrechnungszeitraum
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=160))
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 9, 1, 8, 0), ende=datetime(2026, 9, 1, 16, 0),
                                 dauer_minuten=480, kategorie="Allgemein", quelle="manuell"))
        db.session.commit()
        eid = TimeEntry.query.filter_by(user_id=worker).first().id
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    body = client.get("/admin/entries?jahr=2026&monat=9").get_data(as_text=True)
    assert "Löschen" in body and f"/admin/entries/{eid}/delete" in body
    client.post(f"/admin/entries/{eid}/delete", follow_redirects=True)
    with app.app_context():
        assert TimeEntry.query.filter_by(user_id=worker).count() == 0
    # gesperrt -> löschen blockiert
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=10, status="gesperrt"))
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 10, 1, 8, 0), ende=datetime(2026, 10, 1, 12, 0),
                                 dauer_minuten=240, kategorie="Allgemein", quelle="manuell"))
        db.session.commit()
        eid2 = TimeEntry.query.filter_by(user_id=worker).first().id
    client.post(f"/admin/entries/{eid2}/delete", follow_redirects=True)
    with app.app_context():
        assert TimeEntry.query.filter_by(id=eid2).first() is not None  # nicht gelöscht
    # Mitarbeiter: 403
    client.get("/logout")
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    assert client.post(f"/admin/entries/{eid2}/delete").status_code == 403


def test_admin_pause_summe_nur_admin(client, admin_user, worker, app):
    """Admin-Ansichten zeigen Pause-Spalte + Summenzeile; Mitarbeiter-Ansicht nicht."""
    from datetime import datetime
    from app.models import Abrechnungszeitraum
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=10, status="offen", soll_stunden=160))
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 10, 6, 8, 0), ende=datetime(2026, 10, 6, 16, 30),
                                 dauer_minuten=8 * 60, pause_minuten=30, kategorie="Allgemein", quelle="stempeluhr"))
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 10, 7, 8, 0), ende=datetime(2026, 10, 7, 16, 15),
                                 dauer_minuten=7 * 60 + 45, pause_minuten=15, kategorie="Allgemein", quelle="stempeluhr"))
        db.session.commit()
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    body = client.get("/admin/entries?jahr=2026&monat=10").get_data(as_text=True)
    assert "Summe" in body and "00:45" in body and "16:15" in body  # Pause-Summe 45 min, Dauer-Summe 16:15
    body = client.get(f"/admin/mitarbeiter/{worker}?jahr=2026&monat=10").get_data(as_text=True)
    assert "Summe" in body and "00:45" in body
    client.get("/logout")
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    body = client.get("/entries?jahr=2026&monat=10").get_data(as_text=True)
    assert "Pause" not in body and "Summe" not in body
