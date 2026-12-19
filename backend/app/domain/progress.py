"""Weight and waist trends (spec v1.1 §1B). Weight series are never mixed."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

RULES = {"ewma_alpha": 0.1, "trend_window_days": 21, "min_points": 4, "min_span_days": 10,
         "waist_min_readings": 3, "waist_noise_cm": 1.0}


class MixedSeriesError(ValueError):
    pass


@dataclass(frozen=True)
class WeightPoint:
    day: date
    kg: float
    series: str


@dataclass(frozen=True)
class Trend:
    status: str                      # ok | insufficient_data
    rate_pct_per_week: float | None
    points: int
    smoothed_kg: float | None
    needed_points: int = 0
    span_days: int = 0               # first to last reading in the window; a trend needs min_span_days


def ewma(values: list[float], alpha: float = RULES["ewma_alpha"]) -> list[float]:
    out: list[float] = []
    for v in values:
        out.append(v if not out else alpha * v + (1 - alpha) * out[-1])
    return out


def linear_slope_per_day(points: list[tuple[date, float]]) -> float:
    xs = [(d - points[0][0]).days for d, _ in points]
    ys = [v for _, v in points]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def pick_series(series: dict[str, list]) -> str | None:
    """The one weight series a trend follows: morning weights, else post-workout ones. S5 and the
    dashboard both use this, so the coach and the card never quote different series."""
    for s in ("morning_fasted", "post_workout"):
        if series.get(s):
            return s
    return None


def weight_trend(points: list[WeightPoint], today: date) -> Trend:
    if len({p.series for p in points}) > 1:
        raise MixedSeriesError("weight points come from more than one series")
    window = sorted((p for p in points if (today - p.day).days <= RULES["trend_window_days"]),
                    key=lambda p: p.day)
    span = (window[-1].day - window[0].day).days if window else 0
    if len(window) < RULES["min_points"] or span < RULES["min_span_days"]:
        return Trend("insufficient_data", None, len(window), None,
                     needed_points=max(0, RULES["min_points"] - len(window)), span_days=span)
    pts = [(p.day, p.kg) for p in window]
    slope = linear_slope_per_day(pts)
    mean = sum(p.kg for p in window) / len(window)
    smoothed = ewma([p.kg for p in window])[-1]
    return Trend("ok", round(slope * 7 / mean * 100, 2), len(window), round(smoothed, 2), span_days=span)


def waist_change(readings: list[tuple[date, float]]) -> tuple[str, float | None]:
    """Returns (label, change_cm). Changes under 1 cm are 'no_clear_change'."""
    if len(readings) < RULES["waist_min_readings"]:
        return "insufficient_data", None
    r = sorted(readings)
    delta = round(r[-1][1] - r[0][1], 1)
    if abs(delta) < RULES["waist_noise_cm"]:
        return "no_clear_change", delta
    return ("down" if delta < 0 else "up"), delta
