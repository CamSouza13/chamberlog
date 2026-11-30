"""Conversion, validation, and derived variables for chamber telemetry.

Canonical format: a long table with one row per reading and the columns
``time`` (UTC, ISO 8601 with a trailing Z), ``chamber_id``, ``variable``,
``value``, ``unit``, ``sensor_id``, and ``qc``.
"""
from __future__ import annotations

from typing import Any, Mapping

import numpy as np
import pandas as pd

from .units import convert
from .vocab import COLUMNS, QC_FLAGS, VARIABLES

__all__ = ["from_wide", "to_wide", "validate", "saturation_vapor_pressure", "add_vpd", "read_csv", "write_csv"]

_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _flag(values: np.ndarray, variable: str) -> np.ndarray:
    v = VARIABLES[variable]
    qc = np.where((values < v.low) | (values > v.high), "suspect", "good").astype(object)
    qc[np.isnan(values)] = "missing"
    return qc


def from_wide(df: pd.DataFrame, mapping: Mapping[str, Any]) -> pd.DataFrame:
    """Convert a wide controller export to the canonical long format.

    ``mapping`` has three keys:

    ``time``
        ``{"column": name, "timezone": IANA zone, "format": optional strptime
        format}``. Naive timestamps are localized to ``timezone`` and converted
        to UTC. Timestamps that fall in a daylight-saving gap or overlap raise
        an error, because their UTC time is not defined by the file.
    ``chamber_id``
        Identifier written to every row.
    ``columns``
        ``{source column: {"variable": name, "unit": unit, "sensor_id": optional}}``.

    Values are converted to the canonical unit of each variable. Readings
    outside the plausibility bounds are kept and flagged ``suspect``. Empty or
    non-numeric readings are kept as NaN and flagged ``missing``.
    """
    tspec = mapping["time"]
    if tspec["column"] not in df.columns:
        raise ValueError(f"time column {tspec['column']!r} not found")
    times = pd.to_datetime(df[tspec["column"]], format=tspec.get("format"))
    if times.isna().any():
        raise ValueError("time column contains unparseable values")
    if times.dt.tz is None:
        if "timezone" not in tspec:
            raise ValueError("naive timestamps need a timezone in the mapping")
        times = times.dt.tz_localize(tspec["timezone"], ambiguous="raise", nonexistent="raise")
    stamp = times.dt.tz_convert("UTC").dt.strftime(_TIME_FORMAT)
    if stamp.duplicated().any():
        raise ValueError("duplicate timestamps in source file")

    frames = []
    for column, spec in mapping["columns"].items():
        if column not in df.columns:
            raise ValueError(f"column {column!r} not found in source file")
        variable = spec["variable"]
        if variable not in VARIABLES:
            raise ValueError(f"unknown variable {variable!r} (known: {sorted(VARIABLES)})")
        v = VARIABLES[variable]
        raw = pd.to_numeric(df[column], errors="coerce").to_numpy(dtype=float)
        values = convert(raw, spec["unit"], v.unit, v.dimension)
        frames.append(pd.DataFrame({
            "time": stamp.to_numpy(), "chamber_id": str(mapping["chamber_id"]), "variable": variable,
            "value": values, "unit": v.unit, "sensor_id": str(spec.get("sensor_id", "")), "qc": _flag(values, variable),
        }))
    if not frames:
        raise ValueError("mapping lists no columns")
    out = pd.concat(frames, ignore_index=True)
    return out.sort_values(["time", "variable", "sensor_id"], kind="stable").reset_index(drop=True)[list(COLUMNS)]


def validate(df: pd.DataFrame) -> list[str]:
    """Return a list of problems in a canonical table. Empty means valid."""
    errors: list[str] = []
    if list(df.columns) != list(COLUMNS):
        return [f"columns must be {list(COLUMNS)}, found {list(df.columns)}"]
    parsed = pd.to_datetime(df["time"], format=_TIME_FORMAT, errors="coerce")
    bad_time = parsed.isna()
    if bad_time.any():
        errors.append(f"{int(bad_time.sum())} rows have a time that is not UTC ISO 8601 (YYYY-MM-DDTHH:MM:SSZ)")
    unknown = sorted(set(df["variable"]) - set(VARIABLES))
    if unknown:
        errors.append(f"unknown variables: {unknown}")
    for name, group in df[df["variable"].isin(VARIABLES)].groupby("variable"):
        v = VARIABLES[name]
        wrong = sorted(set(group["unit"]) - {v.unit})
        if wrong:
            errors.append(f"{name}: unit must be {v.unit!r}, found {wrong}")
    bad_qc = sorted(set(df["qc"]) - set(QC_FLAGS))
    if bad_qc:
        errors.append(f"unknown qc flags: {bad_qc}")
    values = pd.to_numeric(df["value"], errors="coerce")
    if (values.isna() & (df["qc"] != "missing")).any():
        errors.append("rows with no numeric value must be flagged missing")
    if (values.notna() & (df["qc"] == "missing")).any():
        errors.append("rows flagged missing must not carry a value")
    if df["chamber_id"].astype(str).str.len().eq(0).any():
        errors.append("chamber_id is required on every row")
    if df.duplicated(["time", "chamber_id", "variable", "sensor_id"]).any():
        errors.append("duplicate readings for the same time, chamber, variable, and sensor")
    return errors


def to_wide(df: pd.DataFrame, include_suspect: bool = True) -> pd.DataFrame:
    """Pivot a canonical table to one column per variable, averaging sensors."""
    keep = df if include_suspect else df[df["qc"] == "good"]
    wide = keep.pivot_table(index=["time", "chamber_id"], columns="variable", values="value", aggfunc="mean")
    wide.columns.name = None
    return wide.reset_index()


def saturation_vapor_pressure(temperature_c):
    """Saturation vapor pressure in kPa at an air temperature in degC.

    Uses equation 11 of Allen et al. (1998), FAO Irrigation and Drainage
    Paper 56: ``0.6108 * exp(17.27 T / (T + 237.3))``.
    """
    t = np.asarray(temperature_c, dtype=float)
    return 0.6108 * np.exp(17.27 * t / (t + 237.3))


def add_vpd(df: pd.DataFrame) -> pd.DataFrame:
    """Append vapor pressure deficit rows computed from air temperature and
    relative humidity at matching times. Only ``good`` readings are used."""
    good = df[(df["qc"] == "good") & df["variable"].isin(["air_temperature", "relative_humidity"])]
    wide = good.pivot_table(index=["time", "chamber_id"], columns="variable", values="value", aggfunc="mean")
    if not {"air_temperature", "relative_humidity"} <= set(wide.columns):
        raise ValueError("air_temperature and relative_humidity are both required")
    wide = wide.dropna(subset=["air_temperature", "relative_humidity"]).reset_index()
    vpd = saturation_vapor_pressure(wide["air_temperature"]) * (1.0 - wide["relative_humidity"] / 100.0)
    rows = pd.DataFrame({"time": wide["time"], "chamber_id": wide["chamber_id"], "variable": "vpd",
                         "value": vpd.to_numpy(), "unit": "kPa", "sensor_id": "derived", "qc": _flag(vpd.to_numpy(), "vpd")})
    out = pd.concat([df[df["variable"] != "vpd"], rows], ignore_index=True)
    return out.sort_values(["time", "variable", "sensor_id"], kind="stable").reset_index(drop=True)[list(COLUMNS)]


def read_csv(path) -> pd.DataFrame:
    """Read a canonical CSV file."""
    return pd.read_csv(path, dtype={"time": str, "chamber_id": str, "variable": str, "unit": str,
                                    "sensor_id": str, "qc": str}, keep_default_na=False,
                       na_values={"value": [""]}).astype({"value": float})


def write_csv(df: pd.DataFrame, path) -> None:
    """Write a canonical CSV file."""
    df.to_csv(path, index=False)
