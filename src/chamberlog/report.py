"""Operator report: summary statistics, data-quality counts, and alerts.

    python -m chamberlog report canonical.csv -o report.html [--limits limits.json]
        [--leak-variable co2 --leak-ambient 420 --leak-start T1 --leak-end T2]

``limits.json`` maps a variable to ``{"low": x, "high": y}``. Readings outside
these operating limits raise an alert. They are separate from the wide
plausibility bounds used for quality flags.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Any, Mapping

import numpy as np
import pandas as pd

from .vocab import VARIABLES

__all__ = ["Report", "summarize", "fit_decay", "render_html"]


@dataclass(frozen=True)
class Report:
    """summary : one row per chamber and variable.
    alerts : human-readable alert strings, most severe first.
    leak : fitted exchange rate, or None."""

    summary: pd.DataFrame
    alerts: list[str]
    leak: dict[str, float] | None = None
    series: dict[tuple[str, str], pd.Series] = field(default_factory=dict, compare=False)


def fit_decay(times: pd.Series, values: pd.Series, ambient: float) -> dict[str, float]:
    """Log-linear fit of a tracer decay. Returns rate per hour, half-life in hours, and R squared."""
    t = pd.to_datetime(times, utc=True)
    hours = (t - t.iloc[0]).dt.total_seconds().to_numpy() / 3600.0
    excess = values.to_numpy(dtype=float) - ambient
    keep = np.isfinite(excess) & (excess > 0)
    if keep.sum() < 3:
        raise ValueError("need at least three readings above the ambient value")
    slope, intercept = np.polyfit(hours[keep], np.log(excess[keep]), 1)
    fitted = slope * hours[keep] + intercept
    resid = np.log(excess[keep]) - fitted
    total = np.log(excess[keep]) - np.log(excess[keep]).mean()
    r2 = 1.0 - float(resid @ resid) / float(total @ total) if float(total @ total) > 0 else 1.0
    k = -float(slope)
    return {"rate_per_hour": k, "half_life_hours": float(np.log(2) / k) if k > 0 else float("inf"),
            "r_squared": r2, "n": int(keep.sum())}


def summarize(
    df: pd.DataFrame,
    limits: Mapping[str, Mapping[str, float]] | None = None,
    *,
    max_missing_fraction: float = 0.05,
    max_gap_factor: float = 3.0,
    leak: Mapping[str, Any] | None = None,
) -> Report:
    """Summarize a canonical table.

    Alerts are raised for readings outside ``limits``, for a missing or
    suspect share above ``max_missing_fraction``, and for a gap between
    readings longer than ``max_gap_factor`` times the median interval.

    ``leak`` may hold ``variable``, ``ambient``, and optional ``start`` and
    ``end`` (UTC ISO strings) to fit a tracer decay over that window.
    """
    limits = dict(limits or {})
    unknown = sorted(set(limits) - set(VARIABLES))
    if unknown:
        raise ValueError(f"limits name unknown variables: {unknown}")
    rows, alerts, series = [], [], {}
    for (chamber, variable), g in df.groupby(["chamber_id", "variable"], sort=True):
        g = g.sort_values("time")
        good = g[g["qc"] == "good"]
        values = good["value"].astype(float)
        times = pd.to_datetime(g["time"], utc=True)
        steps = times.diff().dt.total_seconds().dropna()
        median_step = float(steps.median()) if len(steps) else float("nan")
        longest = float(steps.max()) if len(steps) else float("nan")
        n = len(g)
        n_missing = int((g["qc"] == "missing").sum())
        n_suspect = int((g["qc"] == "suspect").sum())
        row = {"chamber_id": chamber, "variable": variable, "unit": VARIABLES[variable].unit if variable in VARIABLES else "",
               "n": n, "good": len(good), "suspect": n_suspect, "missing": n_missing,
               "first": g["time"].iloc[0], "last": g["time"].iloc[-1],
               "latest": float(values.iloc[-1]) if len(values) else float("nan"),
               "mean": float(values.mean()) if len(values) else float("nan"),
               "min": float(values.min()) if len(values) else float("nan"),
               "max": float(values.max()) if len(values) else float("nan"),
               "median_interval_s": median_step, "longest_gap_s": longest, "below_limit": 0, "above_limit": 0}
        label = f"{chamber} {variable}"
        if variable in limits and len(values):
            lim = limits[variable]
            row["below_limit"] = int((values < lim["low"]).sum()) if "low" in lim else 0
            row["above_limit"] = int((values > lim["high"]).sum()) if "high" in lim else 0
            if row["below_limit"]:
                alerts.append(f"{label}: {row['below_limit']} readings below the lower limit of {lim['low']:g} (minimum {row['min']:g})")
            if row["above_limit"]:
                alerts.append(f"{label}: {row['above_limit']} readings above the upper limit of {lim['high']:g} (maximum {row['max']:g})")
        if n and (n_missing + n_suspect) / n > max_missing_fraction:
            alerts.append(f"{label}: {n_missing} missing and {n_suspect} suspect of {n} readings")
        if len(steps) and median_step > 0 and longest > max_gap_factor * median_step:
            alerts.append(f"{label}: longest gap {longest / 60:.0f} min against a median interval of {median_step / 60:.0f} min")
        rows.append(row)
        series[(chamber, variable)] = pd.Series(values.to_numpy(), index=pd.to_datetime(good["time"], utc=True))
    summary = pd.DataFrame(rows)
    leak_fit = None
    if leak:
        sel = df[(df["variable"] == leak["variable"]) & (df["qc"] == "good")].sort_values("time")
        if "start" in leak:
            sel = sel[sel["time"] >= leak["start"]]
        if "end" in leak:
            sel = sel[sel["time"] <= leak["end"]]
        leak_fit = fit_decay(sel["time"], sel["value"], float(leak["ambient"]))
    return Report(summary, alerts, leak_fit, series)


def _sparkline(s: pd.Series, width: int = 220, height: int = 36) -> str:
    if len(s) < 2 or not np.isfinite(s.to_numpy()).any():
        return ""
    t = (s.index - s.index[0]).total_seconds().to_numpy()
    v = s.to_numpy(dtype=float)
    span_t = t[-1] or 1.0
    lo, hi = np.nanmin(v), np.nanmax(v)
    span_v = (hi - lo) or 1.0
    pts = " ".join(f"{2 + (width - 4) * a / span_t:.1f},{height - 3 - (height - 6) * (b - lo) / span_v:.1f}" for a, b in zip(t, v) if np.isfinite(b))
    return (f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="trend">'
            f'<polyline fill="none" stroke="currentColor" stroke-width="1.2" points="{pts}"/></svg>')


def render_html(report: Report, title: str = "Chamber report") -> str:
    """Render a self-contained HTML page."""
    esc = html.escape
    fmt = lambda x: "" if x != x else f"{x:.4g}"
    rows = []
    for r in report.summary.itertuples(index=False):
        rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in (
            esc(str(r.chamber_id)), esc(r.variable), esc(r.unit), fmt(r.latest), fmt(r.mean), fmt(r.min), fmt(r.max),
            f"{r.good}/{r.n}", str(r.suspect), str(r.missing), _sparkline(report.series.get((r.chamber_id, r.variable), pd.Series(dtype=float))))) + "</tr>")
    alerts = "".join(f"<li>{esc(a)}</li>" for a in report.alerts) or "<li>No alerts.</li>"
    leak = ""
    if report.leak:
        k = report.leak
        leak = (f"<h2>Leak test</h2><p>Exchange rate {k['rate_per_hour']:.4g} per hour "
                f"({100 * 24 * k['rate_per_hour']:.3g} percent of the volume per day), half-life {k['half_life_hours']:.3g} hours, "
                f"R squared {k['r_squared']:.4f}, from {k['n']} readings.</p>")
    first = report.summary["first"].min() if len(report.summary) else ""
    last = report.summary["last"].max() if len(report.summary) else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ font: 15px/1.5 system-ui, sans-serif; margin: 0 auto; max-width: 1100px; padding: 24px 16px 64px; }}
h1 {{ font-size: 1.5rem; margin: 0 0 4px; }} h2 {{ font-size: 1.1rem; margin: 28px 0 8px; }}
.wrap {{ overflow-x: auto; }} table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
th, td {{ text-align: left; padding: 5px 10px; border-bottom: 1px solid rgba(128,128,128,.35); white-space: nowrap; }}
ul.alerts li {{ margin-bottom: 4px; }}
</style></head><body>
<h1>{esc(title)}</h1>
<p>{esc(str(first))} to {esc(str(last))} (UTC). {len(report.alerts)} alert(s).</p>
<h2>Alerts</h2><ul class="alerts">{alerts}</ul>
{leak}
<h2>Variables</h2>
<div class="wrap"><table><thead><tr><th>Chamber</th><th>Variable</th><th>Unit</th><th>Latest</th><th>Mean</th><th>Min</th><th>Max</th><th>Good</th><th>Suspect</th><th>Missing</th><th>Trend</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
<p>Statistics use readings flagged good. Latest is the most recent good reading.</p>
</body></html>
"""
