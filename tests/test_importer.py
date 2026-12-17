import openpyxl

from app.extensions import db
from app.importers import import_stempeluhr_xlsx
from app.models import Abwesenheit, TimeEntry

HEADER = [
    "Vorname", "Nachname", "Datum", "Hinein", "In Origin", "Hinaus", "Out Origin",
    "Dauer", "Projekt", "Mitarbeiternummer", "Zweite Mitarbeiternr.", "Geplant",
    "Gearbeitete Stunden", "Geplante Pause", "Pause", "Saldo", "Abwesenheit",
    "Remarks", "Buchungsstandort", "Department", "Comments",
]


def _write_xlsx(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Zeitbericht"
    ws.append(HEADER)
    # Tag 1: eine Buchung (04:00 brutto, Datei-Pause 00:30 wird IGNORIERT -> nur ArbZG-Regel: 4h < 6h -> keine Pause)
    ws.append(["Max", "Mustermann", "01-09-2026", "08:00", "RFID", "12:00", "RFID",
               "04:00", "", None, "82", "flex", "04:00", "00:00", "00:30", "flex", "00:00",
               "", "Weidenhof GmbH", "Feste", ""])
    # Tag 2: zwei Buchungen -> Folgezeile ohne Name/Datum
    ws.append(["Max", "Mustermann", "02-09-2026", "08:00", "RFID", "12:00", "RFID",
               "04:00", "", None, "82", "flex", "04:00", "00:00", "00:00", "flex", "00:00",
               "", "Weidenhof GmbH", "Feste", ""])
    ws.append([None, None, None, "13:00", "Manuell", "17:00", "Manuell",
               "04:00", "Projekt A", None, None, None, None, None, None, None, None,
               None, "Weidenhof GmbH", "Feste", None])
    # Tag 3: keine Buchung, Abwesenheit
    ws.append(["Max", "Mustermann", "03-09-2026", None, None, None, None,
               "", "", None, "82", "flex", "00:00", "00:00", "00:00", "flex", "Urlaub",
               "", "", "Feste", ""])
    # Unbekannter Mitarbeiter
    ws.append(["Ute", "Unbekannt", "01-09-2026", "08:00", "RFID", "09:00", "RFID",
               "01:00", "", None, "999", "flex", "01:00", "00:00", "00:00", "flex", "00:00",
               "", "", "", ""])
    wb.save(path)


def test_import_stempeluhr(app, admin_user, worker, tmp_path):
    path = tmp_path / "Zeitbericht 2026-09-01 - 2026-09-30.xlsx"
    _write_xlsx(path)

    with app.app_context():
        batch = import_stempeluhr_xlsx(str(path), admin_user, filename=path.name)
        assert batch.zeilen == 5
        assert batch.importiert == 4  # 08-12 + 08-12 + 13-17 + Ute 08-09
        assert batch.abwesenheit == 1  # "Urlaub" am 03-09
        assert batch.fehler == 0
        assert batch.doppelt == 0
        assert batch.neu_mitarbeiter == 1  # Ute Unbekannt automatisch angelegt

        from app.models import User
        ute = User.query.filter_by(personalnummer="999").first()
        assert ute is not None and ute.name == "Ute Unbekannt" and ute.aktiv and ute.role == "mitarbeiter"

        entries = TimeEntry.query.filter_by(quelle="stempeluhr").order_by(TimeEntry.start).all()
        assert len(entries) == 4
        # Max: 01-09 04:00 brutto, Datei-Pause wird ignoriert, ArbZG-Regel greift nicht (< 6 h) -> 240 min, 0 Pause
        max_entries = TimeEntry.query.filter_by(user_id=worker).order_by(TimeEntry.start).all()
        assert max_entries[0].dauer_minuten == 240
        assert max_entries[0].pause_minuten == 0
        assert max_entries[1].dauer_minuten == 240 and max_entries[1].pause_minuten == 0
        assert max_entries[2].kategorie == "Projekt A"
        assert max_entries[2].origin == "Manuell/Manuell"
        # Ute: automatisch angelegt, 1 h ohne Pause
        ute_entry = TimeEntry.query.filter_by(user_id=ute.id).first()
        assert ute_entry.dauer_minuten == 60 and ute_entry.pause_minuten == 0

        absenzen = Abwesenheit.query.all()
        assert len(absenzen) == 1
        assert absenzen[0].typ == "Urlaub"
        assert str(absenzen[0].datum) == "2026-09-03"

        # Erneuter Import derselben Datei -> alles doppelt (auch die Abwesenheit)
        batch2 = import_stempeluhr_xlsx(str(path), admin_user, filename=path.name)
        assert batch2.importiert == 0
        assert batch2.doppelt == 5  # 4 Buchungen + 1 Abwesenheit
        assert batch2.neu_mitarbeiter == 0  # Ute existiert bereits -> kein Duplikat
        assert TimeEntry.query.filter_by(quelle="stempeluhr").count() == 4
        assert Abwesenheit.query.count() == 1
        assert User.query.filter_by(personalnummer="999").count() == 1


def test_import_gesperrter_zeitraum(app, admin_user, worker, tmp_path):
    from app.models import Abrechnungszeitraum

    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="gesperrt"))
        db.session.commit()

    path = tmp_path / "Zeitbericht.xlsx"
    _write_xlsx(path)
    with app.app_context():
        batch = import_stempeluhr_xlsx(str(path), admin_user, filename=path.name)
        assert batch.importiert == 0
        # 3 Buchungen gesperrt + 1 Abwesenheit gesperrt + 1 unbekannter Mitarbeiter
        assert batch.fehler == 5
        assert TimeEntry.query.count() == 0
        assert Abwesenheit.query.count() == 0


def _write_xlsx_pause(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Zeitbericht"
    ws.append(HEADER)
    for r in rows:
        ws.append(r)
    wb.save(path)


def _row(datum, hinein, hinaus, dauer, pause="00:00"):
    return [ "Max", "Mustermann", datum, hinein, "RFID", hinaus, "RFID",
             dauer, "", None, "82", "flex", dauer, "00:00", pause, "flex", "00:00",
             "", "Weidenhof GmbH", "Feste", "" ]


def test_arbzg_pausenregel(app, admin_user, worker, tmp_path):
    """Nur automatische ArbZG-Regel: >6h -> 30 Min, >9h -> 45 Min; Datei-Pause wird ignoriert."""
    from app.models import Setting
    path = tmp_path / "pause.xlsx"
    _write_xlsx_pause(path, [
        _row("01-09-2026", "08:00", "16:30", "08:30", pause="00:45"),  # 8,5h -> 30 min (Datei-Pause 45 ignoriert)
        _row("02-09-2026", "08:00", "18:00", "10:00"),                  # 10h -> 45 min
        _row("03-09-2026", "08:00", "13:00", "05:00"),                  # 5h -> 0
    ])
    with app.app_context():
        batch = import_stempeluhr_xlsx(str(path), admin_user, filename=path.name)
        assert batch.importiert == 3 and batch.fehler == 0
        entries = TimeEntry.query.filter_by(user_id=worker).order_by(TimeEntry.start).all()
        assert (entries[0].dauer_minuten, entries[0].pause_minuten) == (510 - 30, 30)  # 8,5h -> Cap 30
        assert (entries[1].dauer_minuten, entries[1].pause_minuten) == (600 - 45, 45)  # 10h -> 45 min (gesamt Cap)
        assert (entries[2].dauer_minuten, entries[2].pause_minuten) == (300, 0)          # 5h -> keine

        # Regel deaktivierbar -> Datei-Pause auch nicht mehr relevant, keine Pause
        s = Setting(key="pause_regel_aktiv", value="0")
        db.session.add(s)
        db.session.commit()
        TimeEntry.query.delete()
        db.session.commit()
        batch2 = import_stempeluhr_xlsx(str(path), admin_user, filename=path.name)
        entries2 = TimeEntry.query.filter_by(user_id=worker).order_by(TimeEntry.start).all()
        assert all(e.pause_minuten == 0 for e in entries2)
        assert entries2[0].dauer_minuten == 510  # 8,5h voll


def test_pausen_recalc_vormonate(app, admin_user, worker):
    """Rückwirkende ArbZG-Pausenregel für bereits importierte Buchungen (Vormonate)."""
    from datetime import datetime as dt
    from app.models import Setting
    from app.utils import recalc_pausen_stempeluhr

    with app.app_context():
        # simuliert alte Importe (vor der Pausenregel): dauer = brutto, pause = 0
        for day, von, bis in [(1, 8, 16), (2, 8, 18), (3, 8, 13)]:  # 8h, 10h, 5h
            gross = (bis - von) * 60
            db.session.add(TimeEntry(user_id=worker, start=dt(2026, 8, day, von, 0),
                                     ende=dt(2026, 8, day, bis, 0), dauer_minuten=gross,
                                     pause_minuten=0, kategorie="Allgemein", quelle="stempeluhr"))
        db.session.commit()
        changed = recalc_pausen_stempeluhr()
        db.session.commit()
        assert changed == 2  # 8h -> 30 Min, 10h -> 45 Min; 5h bleibt 0
        entries = TimeEntry.query.filter_by(user_id=worker).order_by(TimeEntry.start).all()
        assert (entries[0].dauer_minuten, entries[0].pause_minuten) == (480 - 30, 30)  # 8h -> 30 Min
        assert (entries[1].dauer_minuten, entries[1].pause_minuten) == (600 - 45, 45)  # 10h -> 45 Min
        assert (entries[2].dauer_minuten, entries[2].pause_minuten) == (300, 0)
        # idempotent
        assert recalc_pausen_stempeluhr() == 0
        # Regel aus -> Pause 0, volle Brutto-Dauer
        db.session.add(Setting(key="pause_regel_aktiv", value="0"))
        db.session.commit()
        assert recalc_pausen_stempeluhr() == 2  # 8h und 10h (Pause -> 0)
        db.session.commit()
        entries = TimeEntry.query.filter_by(user_id=worker).order_by(TimeEntry.start).all()
        assert all(e.pause_minuten == 0 for e in entries) and entries[0].dauer_minuten == 480


def test_pausen_recalc_route(client, admin_user, worker, app):
    client.post("/login", data={"email": "admin@test.de", "password": "pw"})
    r = client.post("/admin/pausen/neuberechnen", follow_redirects=True)
    assert r.status_code == 200 and "neu berechnet" in r.get_data(as_text=True)
    # als normaler Mitarbeiter: 403
    client.get("/logout")
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    assert client.post("/admin/pausen/neuberechnen").status_code == 403


def test_pausenregel_3phasen_exakt(app):
    """Pausenregel exakt (pro Buchung, 2. Schwelle 9:30): 6:02->2, 6:30->30, 7:51->30, 9:12->30, 9:30->30, 9:31->31, 10:51->45 (Cap)."""
    from app.utils import auto_pause_minuten
    with app.app_context():
        f = auto_pause_minuten
        assert f(5 * 60 + 59) == 0
        assert f(6 * 60) == 0
        assert f(6 * 60 + 2) == 2
        assert f(6 * 60 + 17) == 17
        assert f(6 * 60 + 30) == 30
        assert f(7 * 60 + 51) == 30     # 7:51 -> Cap 30
        assert f(8 * 60 + 51) == 30
        assert f(9 * 60 + 12) == 30    # 9:12 -> noch 30 (Schwelle erst 9:30)
        assert f(9 * 60 + 30) == 30    # 9:30 -> 30
        assert f(9 * 60 + 31) == 31    # ab 9:31 zusätzlich
        assert f(10 * 60 + 51) == 45   # 10:51 -> Cap 45
        assert f(12 * 60) == 45


def test_pausen_check_cli(app, worker, admin_user, tmp_path):
    """CLI pausen-check zeigt Settings + abweichende Buchungen."""
    from datetime import datetime as dt
    with app.app_context():
        db.session.add(TimeEntry(user_id=worker, start=dt(2026, 10, 25, 12, 0), ende=dt(2026, 10, 25, 22, 51),
                                 dauer_minuten=576, pause_minuten=75, kategorie="Allgemein", quelle="stempeluhr"))
        db.session.commit()
    runner = app.test_cli_runner()
    r = runner.invoke(args=["pausen-check", "--pn", "82", "--datum", "2026-10-25"])
    assert r.exit_code == 0, r.output
    assert "pause_ab_6h_min" in r.output and "ABWEICHEND" in r.output and "brutto=10:51" in r.output
    assert "berechnet: pause=45" in r.output
    # fix via recalc
    r2 = runner.invoke(args=["pausen-neuberechnen"])
    assert r2.exit_code == 0
    with app.app_context():
        e = TimeEntry.query.filter_by(user_id=worker).first()
        assert e.pause_minuten == 45 and e.dauer_minuten == 606


def test_pausen_cap_gesamt_45(app):
    """Regression: pause_ab_9h_min ist GESAMT-Cap (45). 10:51 brutto -> 45, nie 75."""
    from app.models import Setting
    from app.utils import auto_pause_minuten
    with app.app_context():
        db.session.add(Setting(key="pause_ab_9h_min", value="45"))
        db.session.add(Setting(key="pause_ab_6h_min", value="30"))
        db.session.commit()
        assert auto_pause_minuten(651) == 45   # 10:51 (Patrick Hahn 25.10.)
        assert auto_pause_minuten(471) == 30   # 7:51
        assert auto_pause_minuten(543) == 30   # 9:03 -> noch unter 9:30
        assert auto_pause_minuten(585) == 45   # 9:45
