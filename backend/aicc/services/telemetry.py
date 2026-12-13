"""Verbrauch und angemeldetes Konto von Claude Code über OpenTelemetry (OTLP/HTTP, JSON).

Claude Code exportiert auf Wunsch Ereignisse an einen OTLP-Empfänger
(dokumentiert unter https://code.claude.com/docs/en/monitoring-usage). Ausgewertet werden:

- `claude_code.api_request`: Tokens (Eingabe, Ausgabe, Cache-Lesen, Cache-Schreiben), Modell, Dauer
  und geschätzte Kosten – je API-Aufruf, mit `session.id` und bei Subagenten `agent_id`.
- `claude_code.api_error`: Anzahl fehlgeschlagener API-Aufrufe.
- Standardattribut `user.email`: angemeldetes Konto (nur bei OAuth-Anmeldung vorhanden).

`session.id` entspricht der `session_id` der Hooks; dadurch werden Verbrauch, Sitzung und Agenten
verknüpft. Alle übrigen Ereignisse werden verworfen. Inhalte (Eingaben, Antworten, Werkzeugdaten)
liefert Claude Code ohne zusätzliche Schalter nicht – und dieses Modul speichert sie auch nicht.

Herkunft der Werte: Tokens = vom Anbieter gemeldet (Claude Code), Kosten = geschätzt
(laut Dokumentation „Estimated cost“).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind, ObservedStatus
from aicc.models import ObservedAgent, ObservedApiRequest, ObservedSession, ObservedUsageDay, utcnow
from aicc.services import events
from aicc.services.errors import ValidationFailedError

MAIN_AGENT = "main"
API_REQUEST = "api_request"
API_ERROR = "api_error"
_MAX_RECORDS = 5000


# ------------------------------------------------------------------ OTLP-JSON lesen
def _any_value(value: Any) -> Any:
    """Wandelt einen OTLP-JSON-AnyValue in einen Python-Wert (int64 kommt als String)."""
    if not isinstance(value, dict):
        return None
    if "stringValue" in value:
        return value["stringValue"]
    if "intValue" in value:
        try:
            return int(value["intValue"])
        except (TypeError, ValueError):
            return None
    if "doubleValue" in value:
        try:
            return float(value["doubleValue"])
        except (TypeError, ValueError):
            return None
    if "boolValue" in value:
        return bool(value["boolValue"])
    return None  # arrayValue/kvlistValue werden hier nicht benötigt


def _attributes(items: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("key"), str):
                result[item["key"]] = _any_value(item.get("value"))
    return result


@dataclass(frozen=True)
class TelemetryRecord:
    name: str  # ohne Präfix „claude_code.“
    attrs: dict[str, Any]
    occurred_at: datetime


def _event_name(record: dict[str, Any], attrs: dict[str, Any]) -> str:
    name = attrs.get("event.name")
    if not isinstance(name, str):
        body = _any_value(record.get("body"))
        name = body if isinstance(body, str) else ""
    return name.removeprefix("claude_code.")


def _timestamp(record: dict[str, Any], attrs: dict[str, Any]) -> datetime:
    stamp = attrs.get("event.timestamp")
    if isinstance(stamp, str):
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    for key in ("timeUnixNano", "observedTimeUnixNano"):
        try:
            nanos = int(record.get(key) or 0)
        except (TypeError, ValueError):
            nanos = 0
        if nanos > 0:
            return datetime.fromtimestamp(nanos / 1e9, tz=timezone.utc)
    return utcnow()


def parse_logs(payload: Any) -> list[TelemetryRecord]:
    """Zerlegt einen ExportLogsServiceRequest (JSON). Ressourcen-Attribute werden mitgegeben."""
    if not isinstance(payload, dict) or not isinstance(payload.get("resourceLogs", []), list):
        raise ValidationFailedError("Kein gültiger OTLP-Logs-Export (resourceLogs fehlt).")
    records: list[TelemetryRecord] = []
    for resource_logs in payload.get("resourceLogs", []):
        if not isinstance(resource_logs, dict):
            continue
        resource = _attributes((resource_logs.get("resource") or {}).get("attributes"))
        for scope_logs in resource_logs.get("scopeLogs") or []:
            if not isinstance(scope_logs, dict):
                continue
            for record in scope_logs.get("logRecords") or []:
                if not isinstance(record, dict):
                    continue
                attrs = {**resource, **_attributes(record.get("attributes"))}
                records.append(TelemetryRecord(_event_name(record, attrs), attrs, _timestamp(record, attrs)))
                if len(records) > _MAX_RECORDS:
                    raise ValidationFailedError("Zu viele Ereignisse in einem Export.")
    return records


# ------------------------------------------------------------------ Werte
def _int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    if isinstance(value, str):
        try:
            return max(0, int(float(value)))
        except ValueError:
            return 0
    return 0


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str)):
        try:
            number = int(float(value))
        except ValueError:
            return None
        return number if number >= 0 else None
    return None


def _cost_micros(attrs: dict[str, Any]) -> int | None:
    micros = _optional_int(attrs.get("cost_usd_micros"))
    if micros is not None:
        return micros
    cost = attrs.get("cost_usd")
    if isinstance(cost, (int, float, str)) and not isinstance(cost, bool):
        try:
            value = float(cost)
        except ValueError:
            return None
        return round(value * 1_000_000) if value >= 0 else None
    return None


def _text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def _dedupe_key(attrs: dict[str, Any]) -> str:
    for key in ("client_request_id", "request_id"):
        if isinstance(attrs.get(key), str) and attrs[key]:
            return f"{key}:{attrs[key]}"[:200]
    # Fallback: stabiler Fingerabdruck der Werte – identische Wiederholungen zählen nur einmal.
    fingerprint = json.dumps(
        {k: attrs.get(k) for k in sorted(attrs) if k != "event.sequence"}, sort_keys=True, default=str
    )
    return "sha256:" + hashlib.sha256(fingerprint.encode()).hexdigest()


# ------------------------------------------------------------------ Verarbeitung
def _session(db: Session, sid: str, attrs: dict[str, Any], when: datetime) -> ObservedSession:
    obs = db.get(ObservedSession, sid)
    if obs is None:
        # Telemetrie ohne vorherige Hook-Meldung (z. B. Hooks nicht eingerichtet): Sitzung anlegen,
        # Zustand bleibt „unbekannt/ruhend“ – über Aktivität wissen wir dann nichts.
        obs = ObservedSession(
            id=sid,
            account_label="",
            capture="metadata",
            status=ObservedStatus.IDLE,
            status_detail="nur Verbrauchsdaten (keine Hook-Meldungen)",
            started_at=when,
            last_event_at=when,
        )
        db.add(obs)
        db.flush()
    email = _text(attrs.get("user.email"), 320)
    if email:
        obs.account_email = email
        if not obs.account_label:
            # Sitzung ohne Hook-Meldung: Kontobezeichnung von einer Sitzung mit derselben E-Mail übernehmen.
            label = db.scalar(
                select(ObservedSession.account_label)
                .where(ObservedSession.account_email == email, ObservedSession.account_label != "")
                .order_by(ObservedSession.last_event_at.desc())
                .limit(1)
            )
            if label:
                obs.account_label = label
    version = _text(attrs.get("service.version"), 50)
    if version:
        obs.claude_version = version
    return obs


def _agent(db: Session, obs: ObservedSession, agent_id: str, agent_name: str | None) -> ObservedAgent:
    agent = db.get(ObservedAgent, (obs.id, agent_id))
    if agent is None:
        now = utcnow()
        agent = ObservedAgent(
            session_id=obs.id,
            agent_id=agent_id,
            agent_type=(agent_name or ("Haupt-Agent" if agent_id == MAIN_AGENT else "Subagent"))[:200],
            status=ObservedStatus.IDLE if agent_id == MAIN_AGENT else ObservedStatus.ACTIVE,
            started_at=now,
            last_event_at=now,
        )
        db.add(agent)
        db.flush()
    return agent


def _add_usage(target: ObservedSession | ObservedAgent, req: ObservedApiRequest) -> None:
    target.input_tokens += req.input_tokens
    target.output_tokens += req.output_tokens
    target.cache_read_tokens += req.cache_read_tokens
    target.cache_creation_tokens += req.cache_creation_tokens
    target.cost_usd_micros += req.cost_usd_micros or 0
    target.api_request_count += 1


def ingest_logs(db: Session, payload: Any) -> dict[str, int]:
    """Verarbeitet einen OTLP-Logs-Export. Gibt Zähler (übernommen, doppelt, ignoriert) zurück."""
    stats = {"accepted": 0, "duplicates": 0, "ignored": 0}
    touched: dict[str, dict[str, int]] = {}
    for rec in parse_logs(payload):
        sid = _text(rec.attrs.get("session.id"), 100)
        if rec.name not in {API_REQUEST, API_ERROR} or not sid:
            stats["ignored"] += 1
            continue
        obs = _session(db, sid, rec.attrs, rec.occurred_at)
        delta = touched.setdefault(sid, {"tokens": 0, "requests": 0, "errors": 0})
        if rec.name == API_ERROR:
            obs.api_error_count += 1
            delta["errors"] += 1
            stats["accepted"] += 1
            continue

        key = _dedupe_key(rec.attrs)
        exists = db.scalar(
            select(ObservedApiRequest.id).where(
                ObservedApiRequest.session_id == sid, ObservedApiRequest.dedupe_key == key
            )
        )
        if exists is not None:
            stats["duplicates"] += 1
            continue
        agent_id = _text(rec.attrs.get("agent_id"), 100) or MAIN_AGENT
        agent_name = _text(rec.attrs.get("agent.name"), 200)
        req = ObservedApiRequest(
            session_id=sid,
            agent_id=agent_id,
            dedupe_key=key,
            model=_text(rec.attrs.get("model"), 200),
            query_source=_text(rec.attrs.get("query_source"), 100),
            agent_name=agent_name,
            input_tokens=_int(rec.attrs.get("input_tokens")),
            output_tokens=_int(rec.attrs.get("output_tokens")),
            cache_read_tokens=_int(rec.attrs.get("cache_read_tokens")),
            cache_creation_tokens=_int(rec.attrs.get("cache_creation_tokens")),
            cost_usd_micros=_cost_micros(rec.attrs),
            duration_ms=_optional_int(rec.attrs.get("duration_ms")),
            occurred_at=rec.occurred_at,
        )
        db.add(req)
        _add_usage(obs, req)
        _add_usage(_agent(db, obs, agent_id, agent_name), req)
        if req.model and agent_id == MAIN_AGENT:
            obs.model = req.model
        obs.last_usage_at = max(obs.last_usage_at or rec.occurred_at, rec.occurred_at)
        delta["tokens"] += (
            req.input_tokens + req.output_tokens + req.cache_read_tokens + req.cache_creation_tokens
        )
        delta["requests"] += 1
        stats["accepted"] += 1
        db.flush()

    for sid, delta in touched.items():
        owner = db.get(ObservedSession, sid)
        events.record(
            db,
            "observed.usage",
            actor_kind=ActorKind.AGENT,
            data={
                "observed_session_id": sid,
                "account": owner.account_label if owner else "",
                **delta,
            },
        )
    db.commit()
    return stats


# ------------------------------------------------------------------ Auswertung
@dataclass
class UsageTotals:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    cost_usd_micros: int = 0
    api_request_count: int = 0
    cost_complete: bool = True  # False, wenn für mindestens einen Aufruf keine Kosten gemeldet wurden

    def add(self, req: ObservedApiRequest) -> None:
        self.input_tokens += req.input_tokens
        self.output_tokens += req.output_tokens
        self.cache_read_tokens += req.cache_read_tokens
        self.cache_creation_tokens += req.cache_creation_tokens
        self.api_request_count += 1
        if req.cost_usd_micros is None:
            self.cost_complete = False
        else:
            self.cost_usd_micros += req.cost_usd_micros

    def add_day(self, day: ObservedUsageDay) -> None:
        self.input_tokens += day.input_tokens
        self.output_tokens += day.output_tokens
        self.cache_read_tokens += day.cache_read_tokens
        self.cache_creation_tokens += day.cache_creation_tokens
        self.api_request_count += day.api_request_count
        self.cost_usd_micros += day.cost_usd_micros
        self.cost_complete = self.cost_complete and day.cost_complete

    def as_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "total_tokens": self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_creation_tokens,
            "cost_usd_micros": self.cost_usd_micros,
            "cost_complete": self.cost_complete,
            "api_request_count": self.api_request_count,
        }


def usage_overview(db: Session, *, days: int, now: datetime | None = None) -> dict[str, Any]:
    """Verbrauch der letzten `days` Tage (UTC; 0 = alles): gesamt, heute, je Konto, Modell, Tag."""
    now = now or utcnow()
    if days == 0:
        first = (db.scalar(select(func.min(ObservedApiRequest.occurred_at))) or now).date()
        kept = db.scalar(select(func.min(ObservedUsageDay.day)))
        if kept:
            first = min(first, date.fromisoformat(kept))
        days = max(1, (now.date() - first).days + 1)
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = db.execute(
        select(ObservedApiRequest, ObservedSession.account_label, ObservedSession.account_email)
        .join(ObservedSession, ObservedSession.id == ObservedApiRequest.session_id)
        .where(ObservedApiRequest.occurred_at >= start)
    ).all()
    total, today_totals = UsageTotals(), UsageTotals()
    by_account: dict[tuple[str, str], UsageTotals] = {}
    by_model: dict[str, UsageTotals] = {}
    by_day: dict[str, UsageTotals] = {}
    for req, label, email in rows:
        total.add(req)
        if req.occurred_at >= today:
            today_totals.add(req)
        by_account.setdefault((label or "", email or ""), UsageTotals()).add(req)
        by_model.setdefault(req.model or "", UsageTotals()).add(req)
        by_day.setdefault(req.occurred_at.date().isoformat(), UsageTotals()).add(req)
    # Tagessummen bereits gelöschter Sitzungen (ADR 0023)
    for kept_day in db.scalars(
        select(ObservedUsageDay).where(ObservedUsageDay.day >= start.date().isoformat())
    ):
        total.add_day(kept_day)
        if kept_day.day >= today.date().isoformat():
            today_totals.add_day(kept_day)
        account = (kept_day.account_label, kept_day.account_email)
        by_account.setdefault(account, UsageTotals()).add_day(kept_day)
        by_model.setdefault(kept_day.model, UsageTotals()).add_day(kept_day)
        by_day.setdefault(kept_day.day, UsageTotals()).add_day(kept_day)
    day_keys = [(start + timedelta(days=i)).date().isoformat() for i in range(days)]
    return {
        "days": days,
        "since": start,
        "total": total.as_dict(),
        "today": today_totals.as_dict(),
        "by_account": [
            {"account_label": label, "account_email": email or None, **t.as_dict()}
            for (label, email), t in sorted(
                by_account.items(), key=lambda kv: -kv[1].as_dict()["total_tokens"]
            )
        ],
        "by_model": [
            {"model": model or None, **t.as_dict()}
            for model, t in sorted(by_model.items(), key=lambda kv: -kv[1].as_dict()["total_tokens"])
        ],
        "by_day": [{"day": d, **by_day.get(d, UsageTotals()).as_dict()} for d in day_keys],
    }


def session_breakdown(db: Session, session_id: str) -> dict[str, Any]:
    """Verbrauch einer Sitzung je Modell und die letzten API-Aufrufe."""
    reqs = list(
        db.scalars(
            select(ObservedApiRequest)
            .where(ObservedApiRequest.session_id == session_id)
            .order_by(ObservedApiRequest.occurred_at.desc(), ObservedApiRequest.id.desc())
        )
    )
    total = UsageTotals()
    by_model: dict[str, UsageTotals] = {}
    for req in reqs:
        total.add(req)
        by_model.setdefault(req.model or "", UsageTotals()).add(req)
    return {
        "total": total.as_dict(),
        "by_model": [{"model": m or None, **t.as_dict()} for m, t in by_model.items()],
        "recent": reqs[:50],
    }
