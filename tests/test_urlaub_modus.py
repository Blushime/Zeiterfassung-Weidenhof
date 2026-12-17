from datetime import date, datetime

from app.datev import export_datev_unternehmen_online
from app.extensions import db
from app.models import Abrechnungszeitraum, Setting, TimeEntry, Urlaubsantrag, User
from app.utils import urlaub_stunden, urlaubauszahlung_stunden, urlaubskonto


def _set_modus(app, user_id, modus, stunden=8.0):
    with app.app_context():
        u = db.session.get(User, user_id)
        u.urlaub_modus = modus
        u.urlaub_stunden_pro_tag = stunden
        db.session.commit()


def test_urlaubskonto_auszahlung_belastet_nicht(app, worker):
    with app.app_context():
        db.session.add(Urlaubsantrag(user_id=worker, von=date(2026, 9, 7), bis=date(2026, 9, 11),
                                     tage=5, status="genehmigt"))
        _set_modus(app, worker, "konto")
        konto = urlaubskonto(db.session.get(User, worker), 2026)
        assert konto["genommen"] == 5
        _set_modus(app, worker, "auszahlung")
        konto = urlaubskonto(db.session.get(User, worker), 2026)
        assert konto["genommen"] == 0  # Auszahlung belastet das Konto nicht
        assert konto["rest"] == konto["anspruch"]


def test_urlaub_stunden_pro_tag(app, worker):
    with app.app_context():
        u = db.session.get(User, worker)
        assert urlaub_stunden(u, 5) == 40.0  # default 8 h
        u.urlaub_stunden_pro_tag = 7.5
        db.session.commit()
        db.session.refresh(u)
        assert urlaub_stunden(u, 4) == 30.0  # 4 Tage à 7,5 h
        assert urlaubauszahlung_stunden(120 * 60) == 10.0  # 120 h / 12


def test_datev_export_mit_urlaubsauszahlung(app, admin_user, worker):
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen"))
        db.session.add(Setting(key="datev_lohnart_default", value="1000"))
        db.session.add(Setting(key="datev_lohnart_urlaub_auszahlung", value="9000"))
        # 120 h gearbeitet im September
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 9, 1, 8, 0),
                                 ende=datetime(2026, 9, 1, 16, 0), dauer_minuten=480,
                                 kategorie="Allgemein", quelle="stempeluhr"))
        for day in range(2, 31):
            db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 9, day, 8, 0),
                                     ende=datetime(2026, 9, day, 12, 0), dauer_minuten=240,
                                     kategorie="Allgemein", quelle="stempeluhr"))
        _set_modus(app, worker, "auszahlung")
        db.session.commit()

        period = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        csv_data = export_datev_unternehmen_online(period)
        lines = csv_data.strip().split("\r\n")
        # 8 h + 29 Tage à 4 h = 124 h Ist; Auszahlung = 124/12 = 10,33 h
        assert "82;202609;1000;124,00" in lines  # normale Stunden
        assert "82;202609;9000;10,33" in lines   # Urlaubsauszahlung = Ist/12

        # im Konto-Modus darf keine Auszahlungszeile erscheinen
        _set_modus(app, worker, "konto")
        csv_data = export_datev_unternehmen_online(period)
        assert "9000" not in csv_data


def test_urlaubskonto_zaehlt_abwesenheiten_und_antraege(app, worker):
    """Urlaubskonto: Abwesenheiten Typ Urlaub werden mit abgezogen; Duplikate (Antrag+Abw.) nur 1x."""
    from app.models import Abwesenheit
    with app.app_context():
        u = db.session.get(User, worker)
        u.urlaubsanspruch_tage = 30
        u.urlaub_modus = "konto"
        db.session.commit()
        # 2 Tage als Abwesenheit (admin-seitig eingetragen) + 6 Tage als genehmigter Antrag
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 7), typ="Urlaub", quelle="manuell"))
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 8), typ="Urlaub", quelle="manuell"))
        db.session.add(Urlaubsantrag(user_id=worker, von=date(2026, 9, 14), bis=date(2026, 9, 21),
                                     tage=6, status="genehmigt"))
        # Duplikat: 07.09. nochmal als Antrag -> zählt nur 1x
        db.session.add(Urlaubsantrag(user_id=worker, von=date(2026, 9, 7), bis=date(2026, 9, 7),
                                     tage=1, status="genehmigt"))
        # beantragt -> zählt nicht
        db.session.add(Urlaubsantrag(user_id=worker, von=date(2026, 9, 28), bis=date(2026, 9, 29),
                                     tage=2, status="beantragt"))
        db.session.commit()
        konto = urlaubskonto(db.session.get(User, worker), 2026)
        assert konto["genommen"] == 2 + 6  # 8 Tage, Duplikat nur 1x
        assert konto["rest"] == 30 - 8


def test_urlaub_check_cli(app, worker):
    """CLI urlaub-check listet jeden Urlaubstag mit Plan-/Duplikat-Flag und das Konto."""
    from datetime import date
    from app.models import Abwesenheit, Urlaubsantrag
    with app.app_context():
        u = db.session.get(User, worker)
        u.urlaubsanspruch_tage = 30
        u.urlaub_modus = "konto"
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 7), typ="Urlaub", quelle="manuell"))
        db.session.add(Abwesenheit(user_id=worker, datum=date(2026, 9, 12), typ="Urlaub", quelle="manuell"))  # Samstag -> kein Plantag
        db.session.add(Urlaubsantrag(user_id=worker, von=date(2026, 11, 2), bis=date(2026, 11, 3), tage=2, status="genehmigt"))
        db.session.commit()
    r = app.test_cli_runner().invoke(args=["urlaub-check", "--pn", "82", "--jahr", "2026"])
    assert r.exit_code == 0, r.output
    assert "07.09.2026" in r.output and "gezaehlt" in r.output
    assert "12.09.2026" in r.output and "gezaehlt (alle Tage)" in r.output
    assert "genommen=4" in r.output  # 07.09. + Samstag 12.09. (Abw. = alle Tage) + 2 November
