"""Externe API-Endpunkte (mit Secret gegen Missbrauch geschützt):

- POST /api/import/stempeluhr   — XLSX-Export der Stempeluhr (z. B. TimeMoto „Zeitbericht")
                                  per HTTP hochladen → wird wie der manuelle Import verarbeitet.
                                  Header: X-Import-Secret: <import_api_secret>
                                  Multipart: file=<xlsx>
- POST /api/webhooks/timemoto   — Webhook-Events (z. B. TimeMoto Cloud Plus Plan):
                                  JSON {"personalnummer": "…", "timestamp": "ISO-8601", "type": "in"|"out"}
                                  → Kommen/Gehen-Buchung mit quelle="stempeluhr", origin="timemoto-webhook".

Secret setzen/anzeigen:  flask --app run.py import-secret
"""

import tempfile
from datetime import datetime

from flask import Blueprint, current_app, jsonify, request

from .extensions import db
from .importers import import_stempeluhr_xlsx
from .models import Setting, TimeEntry, User
from .utils import auto_pause_minuten, get_or_create_period

bp = Blueprint("api", __name__, url_prefix="/api")


def _secret_ok():
    s = Setting.query.filter_by(key="import_api_secret").first()
    if not s or not s.value:
        return False
    return request.headers.get("X-Import-Secret", "") == s.value


@bp.route("/import/stempeluhr", methods=["POST"])
def import_stempeluhr_api():
    """Stempeluhr-XLSX per API importieren (für automatisierte Exporte, z. B. TimeMoto)."""
    if not _secret_ok():
        return jsonify({"error": "invalid or missing X-Import-Secret"}), 403
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "multipart field 'file' fehlt"}), 400
    admin = User.query.filter_by(role="admin").order_by(User.id).first() or User.query.first()
    if not admin:
        return jsonify({"error": "kein Benutzer im System"}), 500
    suffix = ".xlsx" if f.filename.lower().endswith((".xlsx", ".xlsm")) else ".xlsx"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        f.save(tmp.name)
        path = tmp.name
    try:
        batch = import_stempeluhr_xlsx(path, admin.id, filename=f.filename)
    except Exception as e:
        current_app.logger.exception("API-Import fehlgeschlagen")
        return jsonify({"error": str(e)}), 422
    return jsonify(
        {
            "status": batch.status,
            "batch_id": batch.id,
            "filename": batch.filename,
            "zeilen": batch.zeilen,
            "importiert": batch.importiert,
            "doppelt": batch.doppelt,
            "abwesenheit": batch.abwesenheit,
            "neu_mitarbeiter": batch.neu_mitarbeiter,
            "fehler": batch.fehler,
        }
    ), 200


@bp.route("/webhooks/timemoto", methods=["POST"])
def timemoto_webhook():
    """Webhook-Event (Kommen/Gehen) in eine Buchung umwandeln (TimeMoto Cloud Plus)."""
    if not _secret_ok():
        return jsonify({"error": "invalid or missing X-Import-Secret"}), 403
    data = request.get_json(silent=True) or {}
    pn = str(data.get("personalnummer") or data.get("employee_id") or data.get("pn") or "").strip()
    ts_raw = data.get("timestamp") or data.get("datetime") or data.get("zeit")
    typ = str(data.get("type") or data.get("event") or "").strip().lower()
    if pn and not User.query.filter_by(personalnummer=pn).first():
        return jsonify({"error": f"unbekannte Personalnummer {pn!r}"}), 422
    user = User.query.filter_by(personalnummer=pn).first()
    try:
        ts = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00")).replace(tzinfo=None)
    except (ValueError, TypeError):
        return jsonify({"error": "timestamp fehlt/ungültig (ISO-8601 erwartet)"}), 422
    is_in = typ in ("in", "kommen", "clock_in", "start", "ein")
    is_out = typ in ("out", "gehen", "clock_out", "stop", "aus")
    if not (is_in or is_out):
        return jsonify({"error": "type muss in/out sein"}), 422
    if not user:
        return jsonify({"error": "personalnummer fehlt"}), 422

    get_or_create_period(ts)
    if is_in:
        # offene Buchung schließen, falls vorhanden (vergessener Gehen-Stempel)
        open_e = (
            TimeEntry.query.filter_by(user_id=user.id, quelle="stempeluhr")
            .filter(TimeEntry.ende.is_(None))
            .order_by(TimeEntry.start.desc())
            .first()
        )
        if open_e:
            open_e.ende = ts
            gross = int((open_e.ende - open_e.start).total_seconds() // 60)
            open_e.pause_minuten = auto_pause_minuten(gross)
            open_e.dauer_minuten = max(gross - open_e.pause_minuten, 0)
        e = TimeEntry(
            user_id=user.id, start=ts, ende=None, dauer_minuten=0, pause_minuten=0,
            kategorie="Allgemein", quelle="stempeluhr", origin="timemoto-webhook",
        )
        db.session.add(e)
        db.session.commit()
        return jsonify({"status": "ok", "action": "in", "entry_id": e.id, "user": user.name}), 200
    # out
    open_e = (
        TimeEntry.query.filter_by(user_id=user.id, quelle="stempeluhr")
        .filter(TimeEntry.ende.is_(None))
        .order_by(TimeEntry.start.desc())
        .first()
    )
    if not open_e:
        return jsonify({"error": "keine offene Buchung zum Ausstempeln"}), 422
    open_e.ende = ts if ts > open_e.start else open_e.start
    gross = int((open_e.ende - open_e.start).total_seconds() // 60)
    open_e.pause_minuten = auto_pause_minuten(gross)
    open_e.dauer_minuten = max(gross - open_e.pause_minuten, 0)
    db.session.commit()
    return jsonify(
        {"status": "ok", "action": "out", "entry_id": open_e.id, "user": user.name,
         "dauer_minuten": open_e.dauer_minuten, "pause_minuten": open_e.pause_minuten}
    ), 200
