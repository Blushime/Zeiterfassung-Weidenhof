from datetime import datetime

from app.extensions import db
from app.models import Abrechnungszeitraum, TimeEntry, User
from app.report import build_monthly_pdf
from app.utils import urlaubskonto


def test_pdf_report_route(client, worker, app):
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen"))
        db.session.add(TimeEntry(
            user_id=worker, start=datetime(2026, 9, 1, 8, 0), ende=datetime(2026, 9, 1, 16, 0),
            dauer_minuten=480, kategorie="Allgemein", quelle="manuell",
        ))
        db.session.commit()
    client.post("/login", data={"email": "max@test.de", "password": "pw"})
    resp = client.get("/report?jahr=2026&monat=9")
    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.data.startswith(b"%PDF")
    assert "attachment" in resp.headers["Content-Disposition"]


def test_pdf_build_direct(app, worker):
    with app.app_context():
        db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen"))
        db.session.commit()
        period = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first()
        u = db.session.get(User, worker)
        pdf = build_monthly_pdf(u, period, [], [], 0, 0, 0, urlaubskonto(u, 2026))
        assert pdf.startswith(b"%PDF")
        assert len(pdf) > 500  # sinnvoller Inhalt (Seiten-Stream ggf. komprimiert)
        # gegen ungeeignete Zeichen (nicht latin-1) abgesichert:
        assert isinstance(pdf, bytes)


def test_pdf_ohne_abteilung_kategorie_quelle_lohnliste(app, worker):
    """Monatsbericht-PDF: keine Abteilung, keine Kategorie/Quelle-Spalten, kein '(Lohnliste)'."""
    import zlib
    from datetime import date, datetime
    from app.models import Abrechnungszeitraum, TimeEntry
    from app.report import build_monthly_pdf
    from app.utils import urlaubskonto

    def pdf_text(data: bytes) -> str:
        # fpdf2 komprimiert Streams; Text-Zeilen stecken in ( ... ) Tj — roh + dekomprimiert einsammeln
        import re
        out = []
        for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
            raw = m.group(1)
            try:
                raw = zlib.decompress(raw)
            except Exception:
                pass
            out.append(raw.decode("latin-1", "replace"))
        return "\n".join(out)

    with app.app_context():
        u = db.session.get(User, worker)
        u.department = "Feste"
        p = Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first() or Abrechnungszeitraum(jahr=2026, monat=9, status="offen", soll_stunden=160)
        db.session.add(p) if not p.id else None
        db.session.add(TimeEntry(user_id=worker, start=datetime(2026, 9, 1, 8, 0), ende=datetime(2026, 9, 1, 16, 0),
                                 dauer_minuten=480, kategorie="Projekt X", quelle="stempeluhr",
                                 bemerkung="Kundenmeeting"))
        db.session.commit()
        entries = TimeEntry.query.filter_by(user_id=worker).all()
        pdf = build_monthly_pdf(u, p, entries, [], 480, 160 * 60, 0, urlaubskonto(u, 2026), auszahl_min=160 * 60)
        text = pdf_text(pdf)
        assert "Abteilung" not in text and "Feste" not in text
        assert "Kategorie" not in text and "Quelle" not in text
        assert "Projekt X" not in text and "stempeluhr" not in text
        assert "Lohnliste" not in text and "Ausgezahlt:" in text
        assert "Kundenmeeting" in text and "Datum" in text  # Rest bleibt
