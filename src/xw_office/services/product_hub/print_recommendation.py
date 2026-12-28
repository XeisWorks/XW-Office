"""Replay net demand with FIFO consumption of surplus copies."""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from datetime import date
from typing import Iterable

from xw_office.services.product_hub.inventory_forecast import FinalizedSale
from xw_office.services.product_hub.inventory_policy import ArticleKind, StockAvailability, build_print_plan


@dataclass(frozen=True)
class Comparison:
    minimum: int
    starts: int
    produced: int
    remaining: int
    stock_days: int
    observed: int
    used_within_90: int

    def qualifies(self, baseline: Comparison) -> bool:
        return (
            self.starts < baseline.starts and self.observed > 0
            and self.used_within_90 * 5 >= self.observed * 4
        )


@dataclass(frozen=True)
class ActiveRule:
    quantity: int = 1
    mode: str = "minimum"


def _consume(batches: deque[tuple[date, int]], needed: int, day: date, end: date) -> int:
    used = 0
    while needed:
        printed, count = batches.popleft()
        taken = min(count, needed)
        if (end - printed).days >= 90 and (day - printed).days <= 90:
            used += taken
        needed -= taken
        if count > taken:
            batches.appendleft((printed, count - taken))
    return used


def replay(events: list[tuple[date, int]], end: date, minimum: int, *, multiple: bool = False) -> Comparison:
    batches: deque[tuple[date, int]] = deque()
    starts = produced = remaining = stock_days = observed = used = 0
    previous = events[0][0] if events else end
    for day, quantity in events:
        stock_days += remaining * (day - previous).days
        previous = day
        plan = build_print_plan(
            article_kind=ArticleKind.POD, demand=quantity,
            availability=StockAvailability(remaining, 0), minimum_qty=None if multiple else minimum,
            pod_batch_qty=minimum,
        )
        used += _consume(batches, plan.consume_from_stock, day, end)
        starts += int(plan.print_qty > 0)
        produced += plan.print_qty
        extra = plan.print_qty - plan.shortage
        if extra > 0:
            batches.append((day, extra))
            if (end - day).days >= 90:
                observed += extra
        remaining += plan.print_qty - quantity
    stock_days += remaining * (end - previous).days
    return Comparison(minimum, starts, produced, remaining, stock_days, observed, used)


def _best(candidates: list[Comparison]) -> Comparison:
    baseline = candidates[0]
    eligible = [row for row in candidates[1:] if row.qualifies(baseline)]
    return min([baseline, *eligible], key=lambda row: (row.starts, row.stock_days, row.minimum))


def _choose(events: list[tuple[date, int]], end: date, active: int) -> tuple[Comparison, list[Comparison]]:
    """Expand a winning upper edge while keeping the search bounded."""
    candidates = [replay(events, end, n) for n in range(1, 11)]
    limit = min(100, sum(quantity for _, quantity in events))
    while True:
        winner = _best(candidates)
        edge = len(candidates)
        if winner.minimum != edge or edge >= limit:
            break
        candidates.extend(replay(events, end, n) for n in range(edge + 1, min(edge * 2, limit) + 1))
    if active > len(candidates):
        candidates.append(replay(events, end, active))
    return winner, candidates


def recommend(
    sales: Iterable[FinalizedSale], *, start: date, end: date, rule: ActiveRule = ActiveRule()
) -> dict[str, object]:
    """Use a half-open interval and group sales by day when RUNs are unknown."""
    daily: Counter[date] = Counter()
    for sale in sales:
        if sale.finalized and start <= sale.occurred_on < end:
            daily[sale.occurred_on] += sale.quantity
    if any(value < 0 for value in daily.values()):
        return {"status": "review"}
    events = sorted((day, qty) for day, qty in daily.items() if qty)
    winner, candidates = _choose(events, end, rule.quantity)
    current = replay(events, end, rule.quantity, multiple=rule.mode == "multiple")
    return {
        "status": "low_data" if len(events) < 2 else "ready",
        "minimum": winner.minimum, "active": rule.quantity, "events": len(events),
        "active_mode": rule.mode, "active_comparison": current.__dict__,
        "units": sum(daily.values()), "start": start.isoformat(), "end_exclusive": end.isoformat(),
        "basis": "sale_day", "opening": 0, "version": 2,
        "average_stock": round(winner.stock_days / max(1, (end - start).days), 2),
        "comparison": [row.__dict__ for row in candidates],
    }
