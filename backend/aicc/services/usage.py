"""Verbrauchsdaten. Werte werden nur von Adaptern geschrieben – nie geschätzt, ohne es zu kennzeichnen."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.adapters.base import Measured
from aicc.domain.enums import ActorKind, MeasurementQuality
from aicc.models import UsageRecord
from aicc.schemas import UsageSummaryRow, UsageValue
from aicc.services import events

Q = MeasurementQuality
# Von stark nach schwach. Die Aggregation übernimmt die schwächste Herkunft.
_STRENGTH = [Q.MEASURED, Q.PROVIDER_REPORTED, Q.CALCULATED, Q.ESTIMATED]


def record_usage(
    session: Session,
    *,
    agent_id: str,
    task_id: str | None,
    source: str,
    model: str | None,
    input_tokens: Measured,
    output_tokens: Measured,
    cost: Measured,
    currency: str | None,
    duration_ms: Measured,
    commit: bool = True,
) -> UsageRecord:
    if input_tokens.quality is not output_tokens.quality:
        raise ValueError("Input- und Output-Tokens müssen dieselbe Herkunft haben.")
    if (cost.value is None) != (currency is None):
        raise ValueError("Kosten und Währung müssen gemeinsam angegeben werden.")
    rec = UsageRecord(
        agent_id=agent_id,
        task_id=task_id,
        source=source,
        model=model,
        input_tokens=None if input_tokens.value is None else int(input_tokens.value),
        output_tokens=None if output_tokens.value is None else int(output_tokens.value),
        tokens_quality=input_tokens.quality,
        cost=None if cost.value is None else float(cost.value),
        currency=currency,
        cost_quality=cost.quality,
        duration_ms=None if duration_ms.value is None else int(duration_ms.value),
        duration_quality=duration_ms.quality,
    )
    session.add(rec)
    session.flush()
    events.record(
        session,
        "usage.recorded",
        actor_kind=ActorKind.SYSTEM,
        task_id=task_id,
        agent_id=agent_id,
        data={"usage_id": rec.id, "source": source, "tokens_quality": rec.tokens_quality.value},
    )
    if commit:
        session.commit()
    return rec


def _aggregate(values: Iterable[tuple[float | int | None, MeasurementQuality]]) -> UsageValue:
    total: float = 0.0
    qualities: list[MeasurementQuality] = []
    missing = 0
    for value, quality in values:
        if value is None:
            missing += 1
            continue
        total += value
        qualities.append(quality)
    if not qualities:
        return UsageValue(value=None, quality=Q.UNAVAILABLE, missing_records=missing)
    weakest = max(qualities, key=_STRENGTH.index)
    return UsageValue(value=total, quality=weakest, missing_records=missing)


def summary_by_agent(session: Session) -> list[UsageSummaryRow]:
    grouped: dict[str, list[UsageRecord]] = defaultdict(list)
    for rec in session.scalars(select(UsageRecord).order_by(UsageRecord.id)):
        grouped[rec.agent_id].append(rec)

    def col(
        recs: list[UsageRecord], get: Callable[[UsageRecord], tuple[float | int | None, Q]]
    ) -> UsageValue:
        return _aggregate(get(r) for r in recs)

    rows: list[UsageSummaryRow] = []
    for agent_id, recs in sorted(grouped.items()):
        currencies = {r.currency for r in recs if r.currency}
        if len(currencies) > 1:
            cost = UsageValue(value=None, quality=Q.UNAVAILABLE, missing_records=len(recs))
            currency = None  # gemischte Währungen werden nicht ohne Umrechnungskurs addiert
        else:
            cost = col(recs, lambda r: (r.cost, r.cost_quality))
            currency = next(iter(currencies), None)
        rows.append(
            UsageSummaryRow(
                agent_id=agent_id,
                records=len(recs),
                input_tokens=col(recs, lambda r: (r.input_tokens, r.tokens_quality)),
                output_tokens=col(recs, lambda r: (r.output_tokens, r.tokens_quality)),
                cost=cost,
                currency=currency,
                duration_ms=col(recs, lambda r: (r.duration_ms, r.duration_quality)),
            )
        )
    return rows
