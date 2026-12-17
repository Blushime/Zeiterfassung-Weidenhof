import json
from calendar import monthrange
from datetime import date, datetime, timedelta

from .extensions import db
from .models import Abrechnungszeitraum, Setting, TimeEntry, Urlaubsantrag

# Admin-seitig schaltbare Berechtigungen (Settings-Schlüssel: perm_<name> = "1"/"0")
PERMISSIONS = {
    "timer": "Start/Stopp-Timer erlauben",
    "manual": "Manuelle Buchungen erlauben",
    "edit": "Zeitpassung erlauben (eigene Buchungen bearbeiten/löschen)",
}


def get_setting(key, default=None):
    s = Setting.query.filter_by(key=key).first()
    return s.value if s and s.value not in (None, "") else default


def set_setting(key, value):
    s = Setting.query.filter_by(key=key).first()
    if s is None:
        s = Setting(key=key)
        db.session.add(s)
    s.value = value
    return s


def user_perm_override(user, name):
    """Liefert das benutzerspezifische Override ('0'/'1') oder None, wenn keines gesetzt ist."""
    raw = getattr(user, "perm_overrides", None) if user else None
    if not raw:
        return None
    try:
        v = json.loads(raw).get(name)
        return v if v in ("0", "1") else None
    except Exception:
        return None


def permission_enabled(name, user=None, default=True):
    """Effektive Berechtigung: User-Override > globale Einstellung > default.

    name z. B. 'timer' (Start/Stopp), 'manual' (manuelle Buchungen), 'edit' (Zeitpassung).
    """
    if name not in PERMISSIONS:
        return default
    if user is not None:
        ov = user_perm_override(user, name)
        if ov is not None:
            return ov == "1"
    return get_setting(f"perm_{name}", "1" if default else "0") == "1"


def parse_datum(value):
    """Wandelt Zellenwerte (str 'DD-MM-YYYY' / 'YYYY-MM-DD' / datetime / date) in ein date um."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def parse_time(value):
    """Wandelt Zellenwerte (str 'HH:MM' / time / datetime) in ein time um."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.time()
    if hasattr(value, "hour") and hasattr(value, "minute"):
        return value
    s = str(value).strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).time()
        except ValueError:
            pass
    return None


def parse_hhmm(value):
    """'HH:MM' -> Minuten (int) oder None."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        h, m = s.split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return None


def parse_stunden(value):
    """Stundenangabe parsen: 'HH:MM' (z. B. '160:30') ODER Dezimal ('160.5' / '160,5' / '160').
    Liefert Stunden als float. ValueError bei ungültig."""
    s = str(value).strip().replace(",", ".")
    if not s:
        raise ValueError("leer")
    if ":" in s:
        h, m = s.split(":", 1)
        h, m = int(h), int(m)
        if m < 0 or m > 59:
            raise ValueError("Minuten 00-59")
        return h + m / 60.0
    return float(s)


def fmt_hhmm(minuten):
    if minuten is None:
        return "00:00"
    sign = "-" if minuten < 0 else ""
    minuten = abs(int(minuten))
    return f"{sign}{minuten // 60:02d}:{minuten % 60:02d}"


def workdays_between(von: date, bis: date) -> int:
    """Arbeitstage (Mo-Fr) inkl. Start- und Endtag."""
    count = 0
    d = von
    while d <= bis:
        if d.weekday() < 5:
            count += 1
        d += timedelta(days=1)
    return count


DEFAULT_PLAN = {0, 1, 2, 3, 4}  # Mo-Fr


def user_plan_days(user) -> set:
    """Wochentage (0=Mo..6=So) laut individuellem Arbeitsplan des Mitarbeiters; leer -> Mo-Fr."""
    raw = getattr(user, "arbeitsplan", None) or ""
    try:
        days = {int(x) for x in raw.split(",") if x.strip() != ""}
    except ValueError:
        days = set()
    return days if days else set(DEFAULT_PLAN)


def plan_days_between(user, von: date, bis: date) -> int:
    """Tage im Bereich [von, bis], die laut Arbeitsplan des Mitarbeiters Arbeitstage sind."""
    plan = user_plan_days(user)
    count = 0
    d = von
    while d <= bis:
        if d.weekday() in plan:
            count += 1
        d += timedelta(days=1)
    return count


def workdays_in_month(jahr: int, monat: int) -> int:
    last = monthrange(jahr, monat)[1]
    return workdays_between(date(jahr, monat, 1), date(jahr, monat, last))


def period_bounds(period):
    start = datetime(period.jahr, period.monat, 1)
    if period.monat == 12:
        end = datetime(period.jahr + 1, 1, 1)
    else:
        end = datetime(period.jahr, period.monat + 1, 1)
    return start, end


def period_for(jahr, monat):
    if not jahr or not monat:
        return None
    return Abrechnungszeitraum.query.filter_by(jahr=jahr, monat=monat).first()


def get_or_create_period(dt: datetime) -> Abrechnungszeitraum:
    p = period_for(dt.year, dt.month)
    if p is None:
        p = Abrechnungszeitraum(jahr=dt.year, monat=dt.month, status="offen")
        db.session.add(p)
        db.session.flush()
    return p


def entries_in_period(user_id, period):
    s, e = period_bounds(period)
    return (
        TimeEntry.query.filter(
            TimeEntry.user_id == user_id, TimeEntry.start >= s, TimeEntry.start < e
        )
        .order_by(TimeEntry.start)
        .all()
    )


def ist_minuten(user_id, period) -> int:
    return sum(en.dauer for en in entries_in_period(user_id, period))


def soll_minuten(user, period) -> int:
    """Soll-Minuten für einen Monat.

    Priorität:
    1. hat_soll=False (z. B. Minijobber) -> 0, Saldo = Ist
    2. individueller Monats-Soll des Mitarbeiters (soll_stunden_monat)
    3. Monats-Soll des Abrechnungszeitraums (soll_stunden, global vom Admin)
    4. Fallback (Legacy): Soll_wochenstunden/5 x Werktage
    """
    if not getattr(user, "hat_soll", True):
        return 0
    if getattr(user, "soll_stunden_monat", None):
        return int(round(user.soll_stunden_monat * 60))
    if getattr(period, "soll_stunden", None):
        return int(round(period.soll_stunden * 60))
    return int(round(user.soll_wochenstunden / 5 * workdays_in_month(period.jahr, period.monat) * 60))


def auto_pause_minuten(dauer_brutto_min: int) -> int:
    """Pausenregelung pro Buchung (brutto), konfigurierbar in den Settings:

    - T <= 6:00            -> 0
    - 6:00 < T <= 9:30     -> Minuten über 6:00, gedeckelt auf pause_ab_6h_min (Default 30)
                              (6:02 -> 2, 6:17 -> 17, 6:30 -> 30, 7:51 -> 30, 9:12 -> 30)
      Logik: 6 h Arbeit + 30 Min Pause + 3 h am Stück = 9:30
    - T > 9:30             -> 30 + Minuten über 9:30, insgesamt gedeckelt auf pause_ab_9h_min
                              (Default 45 = GESAMT-Cap) => 9:31 -> 31, 9:45 -> 45, 10:51 -> 45
    Zweite Schwelle = pause_frei_bis_min (Default 570 = 9:30). Deaktivierbar via pause_regel_aktiv=0.
    """
    s = Setting.query.filter_by(key="pause_regel_aktiv").first()
    if s is not None and s.value == "0":
        return 0

    def _num(key, default):
        row = Setting.query.filter_by(key=key).first()
        if row and row.value:
            try:
                return float(row.value.replace(",", "."))
            except ValueError:
                pass
        return default

    cap6 = int(_num("pause_ab_6h_min", 30.0))       # Cap Phase 1 (Minuten über 6h)
    schwelle2 = int(_num("pause_frei_bis_min", 570.0))  # ab 9:30 Uhr
    cap9 = int(_num("pause_ab_9h_min", 45.0))        # GESAMT-Cap ab 9:00 (Default 45)
    t = int(dauer_brutto_min)
    if t <= 6 * 60:
        return 0
    if t <= schwelle2:
        return min(t - 6 * 60, cap6)
    return min(cap6 + (t - schwelle2), cap9)


def recalc_pausen_stempeluhr() -> int:
    """Wendet die ArbZG-Pausenregel rückwirkend auf ALLE bestehenden Stempeluhr-Buchungen an
    (auch Vormonate, die vor Einführung der Regel importiert wurden).
    Brutto = ende - start, Pause = auto_pause_minuten(brutto), dauer = brutto - pause.
    Liefert die Anzahl der geänderten Buchungen. Idempotent."""
    from .models import TimeEntry

    changed = 0
    for e in TimeEntry.query.filter_by(quelle="stempeluhr").filter(TimeEntry.ende.isnot(None)).all():
        gross = int((e.ende - e.start).total_seconds() // 60)
        pause = auto_pause_minuten(gross)
        netto = max(0, gross - pause)
        if (e.pause_minuten or 0) != pause or (e.dauer_minuten or 0) != netto:
            e.pause_minuten = pause
            e.dauer_minuten = netto
            changed += 1
    return changed


def auszahl_minuten(user, period) -> int:
    """Ausgezahlte Stunden (Lohnliste) dieses Zeitraums in Minuten.
    Existiert ein Lohnlisten-Eintrag, gilt exakt dieser Wert (auch 0 = nichts ausgezahlt).
    Ohne Eintrag greift der Default: Soll-Stunden (bzw. Minijobber: 1:20 gedeckelt auf die Grenze)."""
    from .models import LohnlisteRow

    row = LohnlisteRow.query.filter_by(period_id=period.id, user_id=user.id).first()
    if row is not None:
        return int(round((row.auszahl_stunden or 0) * 60))
    return auszahl_default_minuten(user, period, ist_minuten(user.id, period))


def minijob_params():
    """(Stundensatz EUR, Minijob-Grenze EUR) aus den Settings; Defaults 20 EUR / 556 EUR."""
    satz, grenze = 20.0, 556.0
    s = Setting.query.filter_by(key="minijob_stundensatz").first()
    if s and s.value:
        try:
            satz = float(s.value.replace(",", "."))
        except ValueError:
            pass
    s = Setting.query.filter_by(key="minijob_grenze").first()
    if s and s.value:
        try:
            grenze = float(s.value.replace(",", "."))
        except ValueError:
            pass
    return satz, grenze


def auszahl_default_minuten(user, period, ist_min) -> int:
    """Default-Auszahlung (Lohnliste):
    - Minijobber (kein Soll): 1:20-Regel — Ist-Stunden, gedeckelt auf Minijob-Grenze / Stundensatz.
      Stunden über der Grenze landen automatisch im Zeitkonto (Saldo = Ist - Ausgezahlt).
    - andere Mitarbeiter: feste Auszahlung = Soll-Stunden des Monats.
    """
    soll = soll_minuten(user, period)
    if not getattr(user, "hat_soll", True):
        satz, grenze = minijob_params()
        cap_h = (grenze / satz) if satz > 0 else 0.0
        return int(round(min(ist_min / 60.0, cap_h) * 60))
    return soll


def _abwesenheit_tage_in_period(user, period, typ) -> int:
    """Tage des Typs (z. B. 'Urlaub'/'Krank') im Zeitraum.

    Abwesenheiten (manuell/importiert) zählen ALLE Kalendertage — auch wenn der Tag nicht
    im Arbeitsplan liegt (Sonderwochen, z. B. dienstags arbeiten)."""
    from .models import Abwesenheit

    s, e = period_bounds(period)
    sd, ed = s.date(), (e - timedelta(days=1)).date()
    return (
        Abwesenheit.query.filter_by(user_id=user.id, typ=typ)
        .filter(Abwesenheit.datum >= sd, Abwesenheit.datum <= ed)
        .count()
    )


def _antrag_tage_in_period(user, period) -> int:
    """Genehmigte Urlaubsantrag-Tage im Zeitraum laut Arbeitsplan."""
    from .models import Urlaubsantrag

    s, e = period_bounds(period)
    sd, ed = s.date(), (e - timedelta(days=1)).date()
    plan = user_plan_days(user)
    days = set()
    for ant in Urlaubsantrag.query.filter_by(user_id=user.id, status="genehmigt"):
        lo, hi = max(ant.von, sd), min(ant.bis, ed)
        d = lo
        while d <= hi:
            if d.weekday() in plan:
                days.add(d)
            d += timedelta(days=1)
    return len(days)


def urlaub_tage_in_period(user, period) -> int:
    """Urlaubstage im Zeitraum: Abwesenheiten Typ Urlaub zählen ALLE Kalendertage (manuell
    eingetragen = immer gewollt); genehmigte Anträge nur Plan-Tage. Duplikate nur 1×."""
    from .models import Abwesenheit

    s, e = period_bounds(period)
    sd, ed = s.date(), (e - timedelta(days=1)).date()
    plan = user_plan_days(user)
    days = set()
    # Abwesenheiten: alle Tage im Zeitraum
    for a in Abwesenheit.query.filter_by(user_id=user.id, typ="Urlaub").filter(
        Abwesenheit.datum >= sd, Abwesenheit.datum <= ed
    ):
        days.add(a.datum)
    # Anträge: nur Plan-Tage (automatisch ausgefüllt)
    from .models import Urlaubsantrag
    for ant in Urlaubsantrag.query.filter_by(user_id=user.id, status="genehmigt"):
        lo, hi = max(ant.von, sd), min(ant.bis, ed)
        d = lo
        while d <= hi:
            if d.weekday() in plan:
                days.add(d)
            d += timedelta(days=1)
    return len(days)


def krank_tage_in_period(user, period) -> int:
    """Krankheitstage im Zeitraum (Abwesenheiten Typ 'Krank', nur Plan-Tage)."""
    return _abwesenheit_tage_in_period(user, period, "Krank")


def neutral_minuten_in_period(user, period) -> int:
    """Zeitkonto-neutrale Minuten (Urlaub + Krank) im Zeitraum.

    Nur für Mitarbeiter im Urlaubsmodus 'konto' (Nicht-Minijobber). Admin-Override aus der
    Lohnliste (urlaub_tage_override/krank_tage_override) schlägt die automatische Ermittlung.
    """
    if urlaub_modus(user) != "konto":
        return 0
    from .models import LohnlisteRow

    row = LohnlisteRow.query.filter_by(period_id=period.id, user_id=user.id).first()
    ut = row.urlaub_tage_override if (row and row.urlaub_tage_override is not None) else urlaub_tage_in_period(user, period)
    kt = row.krank_tage_override if (row and row.krank_tage_override is not None) else krank_tage_in_period(user, period)
    return int(round((ut + kt) * (user.urlaub_stunden_pro_tag or 8) * 60))


def urlaub_minuten_in_period(user, period) -> int:
    """Nur-Urlaub-Minuten (Anzeige) — zeitkonto-neutral, Modus 'konto'."""
    if urlaub_modus(user) != "konto":
        return 0
    return urlaub_tage_in_period(user, period) * int(round((user.urlaub_stunden_pro_tag or 8) * 60))


def monat_saldo_minuten(user, period) -> int:
    """Monats-Bewegung des Zeitkontos = Ist - Ausgezahlt + Urlaub (neutral).

    Ausgezahlt = Lohnlisten-Eintrag (auch explizit 0 -> Saldo = Ist), sonst Default
    (Soll-Stunden bzw. Minijobber-Cap). Urlaub wird wieder gutgeschrieben, damit
    Urlaubstage den Saldo nicht ins Minus ziehen.
    """
    return ist_minuten(user.id, period) - auszahl_minuten(user, period) + neutral_minuten_in_period(user, period)


def saldo_minuten(user, period) -> int:
    """Zeitkonto-Saldo (kumuliert) bis inkl. gewähltem Zeitraum:
    Anfangsbestand des Mitarbeiters + Summe aller Monats-Salden bis dahin."""
    total = getattr(user, "anfangsbestand_minuten", 0) or 0
    q = Abrechnungszeitraum.query.filter(
        (Abrechnungszeitraum.jahr < period.jahr)
        | ((Abrechnungszeitraum.jahr == period.jahr) & (Abrechnungszeitraum.monat <= period.monat))
    ).all()
    for p in q:
        total += monat_saldo_minuten(user, p)
    return total


def urlaub_modus(user):
    """'konto' (default) oder 'auszahlung' (Zwölftel der Monatsstunden, belastet nicht das Konto)."""
    return getattr(user, "urlaub_modus", None) or "konto"


def urlaub_stunden(user, tage) -> float:
    """Urlaubstage -> Stunden (pro Mitarbeiter konfigurierbar, Default 8 h/Tag)."""
    return round((tage or 0) * (getattr(user, "urlaub_stunden_pro_tag", None) or 8.0), 2)


def urlaubauszahlung_stunden(ist_minuten) -> float:
    """Auszahlungsmodus: Zwölftel der gearbeiteten Monatsstunden."""
    return round((ist_minuten or 0) / 60 / 12, 2)


def urlaub_tage_im_jahr(user, jahr: int) -> int:
    """Genommene Urlaubstage im Jahr: genehmigte Anträge (nur Plan-Tage) + Abwesenheiten
    Typ „Urlaub" (ALLE Kalendertage — manuell eingetragen zählt immer). Duplikate nur 1×."""
    from .models import Abwesenheit, Urlaubsantrag

    plan = user_plan_days(user)
    days = set()
    # Abwesenheiten: alle Kalendertage des Jahres (manuell eingetragen = immer gewollt)
    for a in Abwesenheit.query.filter_by(user_id=user.id, typ="Urlaub").filter(
        db.extract("year", Abwesenheit.datum) == jahr
    ):
        days.add(a.datum)
    # Anträge: nur Plan-Tage
    for ant in Urlaubsantrag.query.filter_by(user_id=user.id, status="genehmigt").filter(
        db.extract("year", Urlaubsantrag.von) == jahr
    ):
        d = ant.von
        while d <= ant.bis:
            if d.year == jahr and d.weekday() in plan:
                days.add(d)
            d += timedelta(days=1)
    return len(days)


def urlaubskonto(user, jahr: int) -> dict:
    anspruch = user.urlaubsanspruch_tage
    if urlaub_modus(user) == "auszahlung":
        genommen = 0  # Auszahlungsmodus belastet das Urlaubskonto nicht
    else:
        genommen = urlaub_tage_im_jahr(user, jahr)  # Anträge + Abwesenheiten Typ Urlaub
    return {"jahr": jahr, "anspruch": anspruch, "genommen": genommen, "rest": anspruch - genommen}
