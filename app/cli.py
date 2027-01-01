import click
from flask.cli import with_appcontext

from .extensions import db
from .models import Abrechnungszeitraum, User
from .utils import recalc_pausen_stempeluhr


def register_cli(app):
    @app.cli.command("create-admin")
    @click.option("--email", prompt=True, help="E-Mail des Admin-Kontos")
    @click.option("--name", prompt=True, help="Anzeigename")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    @with_appcontext
    def create_admin(email, name, password):
        """Legt das erste Admin-Konto an."""
        if User.query.filter(db.func.lower(User.email) == email.lower()).first():
            click.echo("Es existiert bereits ein Konto mit dieser E-Mail.")
            return
        u = User(email=email.lower(), name=name, role="admin", aktiv=True)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f"Admin-Konto angelegt: {email}")

    @app.cli.command("pausen-neuberechnen")
    @with_appcontext
    def pausen_neuberechnen():
        """ArbZG-Pausenregel rückwirkend auf alle Stempeluhr-Buchungen anwenden (Vormonate)."""
        changed = recalc_pausen_stempeluhr()
        db.session.commit()
        click.echo(f"{changed} Buchung(en) angepasst.")

    @app.cli.command("pausen-check")
    @click.option("--pn", "personalnummer", default=None, help="Personalnummer des Mitarbeiters")
    @click.option("--datum", default=None, help="nur ein Datum, z. B. 2026-10-25")
    @with_appcontext
    def pausen_check(personalnummer, datum):
        """Diagnose: zeigt pro Stempeluhr-Buchung Brutto, gespeicherte Pause/Dauer und neu berechnete Werte + Settings."""
        from .models import Setting, TimeEntry, User
        from .utils import auto_pause_minuten

        for key in ("pause_regel_aktiv", "pause_ab_6h_min", "pause_frei_bis_min", "pause_ab_9h_min"):
            row = Setting.query.filter_by(key=key).first()
            click.echo(f"Setting {key} = {row.value if row else None!r}")
        q = TimeEntry.query.filter_by(quelle="stempeluhr").filter(TimeEntry.ende.isnot(None))
        if personalnummer:
            u = User.query.filter_by(personalnummer=personalnummer).first()
            if not u:
                click.echo(f"Kein Mitarbeiter mit Personalnummer {personalnummer!r}. Vorhanden:")
                for x in User.query.order_by(User.name).all():
                    click.echo(f"  pn={x.personalnummer!r}  {x.name}  ({x.email})")
                return
            q = q.filter_by(user_id=u.id)
            click.echo(f"Mitarbeiter: {u.name} (pn {u.personalnummer})")
        if datum:
            from datetime import datetime as _dt
            d = _dt.strptime(datum, "%Y-%m-%d").date()
            q = q.filter(TimeEntry.start >= _dt(d.year, d.month, d.day), TimeEntry.start < _dt(d.year, d.month, d.day).replace(day=d.day) + __import__("datetime").timedelta(days=1))
        for e in q.order_by(TimeEntry.start).all():
            gross = int((e.ende - e.start).total_seconds() // 60)
            calc = auto_pause_minuten(gross)
            flag = "OK" if (e.pause_minuten or 0) == calc else "ABWEICHEND"
            click.echo(
                f"{e.start:%d.%m.%Y %H:%M}-{e.ende:%H:%M} brutto={gross//60}:{gross%60:02d} "
                f"| gespeichert: dauer={e.dauer_minuten} pause={e.pause_minuten} "
                f"| berechnet: pause={calc} dauer={gross-calc} -> {flag}"
            )

    @app.cli.command("urlaub-check")
    @click.option("--pn", "personalnummer", default=None, help="Personalnummer des Mitarbeiters")
    @click.option("--jahr", default=None, help="Jahr, z. B. 2026 (Default: aktuelles Jahr)")
    @with_appcontext
    def urlaub_check(personalnummer, jahr):
        """Diagnose Urlaubskonto: listet jeden Urlaubstag (Antrag/Abwesenheit) mit Plan-/Duplikat-Flag."""
        from .models import Abwesenheit, Urlaubsantrag, User
        from .utils import urlaub_tage_im_jahr, urlaubskonto, user_plan_days

        jahr = int(jahr) if jahr else datetime.now().year
        u = User.query.filter_by(personalnummer=personalnummer).first() if personalnummer else None
        if personalnummer and not u:
            click.echo(f"Kein Mitarbeiter mit Personalnummer {personalnummer!r}. Vorhanden:")
            for x in User.query.order_by(User.name).all():
                click.echo(f"  pn={x.personalnummer!r}  {x.name}  ({x.email})")
            return
        users = [u] if u else User.query.filter_by(aktiv=True).order_by(User.name).all()
        for usr in users:
            plan = user_plan_days(usr)
            click.echo(f"== {usr.name} (pn {usr.personalnummer}) jahr={jahr} modus={usr.urlaub_modus} plan={sorted(plan)}")
            seen = set()
            for a in Abwesenheit.query.filter_by(user_id=usr.id, typ="Urlaub").filter(
                db.extract("year", Abwesenheit.datum) == jahr
            ).order_by(Abwesenheit.datum):
                dup = a.datum in seen
                if not dup:
                    seen.add(a.datum)
                click.echo(f"  Abw.   {a.datum:%d.%m.%Y} ({a.datum:%a}) quelle={a.quelle} -> "
                           + ("gezaehlt (alle Tage)" if not dup else "DUPLIKAT"))
            for ant in Urlaubsantrag.query.filter_by(user_id=usr.id, status="genehmigt").filter(
                db.extract("year", Urlaubsantrag.von) == jahr
            ).order_by(Urlaubsantrag.von):
                d = ant.von
                while d <= ant.bis:
                    if d.year == jahr:
                        ok = d.weekday() in plan
                        dup = d in seen
                        if ok and not dup:
                            seen.add(d)
                        click.echo(f"  Antrag {ant.von:%d.%m.%Y}-{ant.bis:%d.%m.%Y} tag {d:%d.%m.%Y} ({d:%a}) -> "
                                   + ("gezaehlt" if ok and not dup else ("DUPLIKAT" if dup else "KEIN Plantag")))
                    d += __import__("datetime").timedelta(days=1)
            k = urlaubskonto(usr, jahr)
            click.echo(f"  => genommen={k['genommen']} rest={k['rest']} anspruch={k['anspruch']} (berechnet tage={urlaub_tage_im_jahr(usr, jahr)})")

    @app.cli.command("import-secret")
    @with_appcontext
    def import_secret():
        """Secret für die Import-/Webhook-API setzen/anzeigen (Header X-Import-Secret)."""
        import secrets as _s
        from .models import Setting
        row = Setting.query.filter_by(key="import_api_secret").first()
        if not row:
            row = Setting(key="import_api_secret", value=_s.token_hex(24))
            db.session.add(row)
            db.session.commit()
            click.echo("Neu gesetzt:")
        else:
            click.echo("Aktuelles Secret:")
        click.echo(row.value)

    @app.cli.command("seed-demo")
    @with_appcontext
    def seed_demo():
        """Demo-Daten: Admin + Beispiel-Mitarbeiter + Abrechnungszeitraum 2026-09."""
        if not User.query.filter_by(email="admin@beispiel.de").first():
            a = User(email="admin@beispiel.de", name="Demo Admin", role="admin", personalnummer="1", aktiv=True)
            a.set_password("admin123")
            db.session.add(a)
        for pn, name, dept in [
            ("82", "Sevgi Akyol", "Minijobber"),
            ("77", "Ulrike Willmer", "Feste"),
            ("8537243", "Julia Gentemann", "Feste"),
        ]:
            if not User.query.filter_by(personalnummer=pn).first():
                u = User(
                    email=f"mitarbeiter{pn}@beispiel.de",
                    name=name,
                    role="mitarbeiter",
                    personalnummer=pn,
                    department=dept,
                    aktiv=True,
                )
                u.set_password("demo123")
                db.session.add(u)
        if not Abrechnungszeitraum.query.filter_by(jahr=2026, monat=9).first():
            db.session.add(Abrechnungszeitraum(jahr=2026, monat=9, status="offen"))
        db.session.commit()
        click.echo("Demo-Daten angelegt (Login: admin@beispiel.de / admin123).")
