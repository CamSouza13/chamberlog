"""Draft a mapping file from the column headers of a wide export.

The suggestion is a starting point. Header text is matched against keyword
rules, so every entry must be reviewed before use. Units that could not be
read from a header are listed in the returned notes.
"""
from __future__ import annotations

import re
from typing import Any

import pandas as pd

from .vocab import VARIABLES

__all__ = ["suggest_mapping"]

# (variable, keywords). Order matters: more specific rules first.
_VARIABLE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("water_temperature", ("water temp", "solution temp", "reservoir temp", "nutrient temp")),
    ("dissolved_oxygen", ("dissolved", "d.o.")),
    ("tan", ("tan", "ammonia", "nh3", "nh4")),
    ("nitrite_n", ("nitrite", "no2")),
    ("nitrate_n", ("nitrate", "no3")),
    ("alkalinity", ("alkalinity", "alk")),
    ("flow_rate", ("flow",)),
    ("water_level", ("level", "depth")),
    ("co2", ("co2", "carbon dioxide")),
    ("o2", ("o2", "oxygen")),
    ("relative_humidity", ("rh", "humid")),
    ("vpd", ("vpd", "vapor pressure deficit", "vapour pressure deficit")),
    ("ppfd", ("ppfd", "par", "photon")),
    ("pressure", ("baro", "pressure")),
    ("ec", ("ec", "conductivity")),
    ("ph", ("ph",)),
    ("air_temperature", ("temp",)),
]
# (unit, regular expression on the lower-cased header)
_UNIT_RULES: list[tuple[str, str]] = [
    ("degF", r"(°\s*f|deg\s*f|\(f\)|\bf\b)"), ("degC", r"(°\s*c|deg\s*c|\(c\)|\bc\b)"), ("K", r"(\(k\)|\bkelvin\b)"),
    ("uS/cm", r"(us/cm|µs/cm|μs/cm)"), ("mS/cm", r"ms/cm"), ("dS/m", r"ds/m"),
    ("hPa", r"\bhpa\b"), ("kPa", r"\bkpa\b"), ("mbar", r"\bmbar\b"), ("psi", r"\bpsi\b"), ("Pa", r"\bpa\b"),
    ("ppm", r"\bppm\b"), ("percent", r"(%|percent)"), ("umol/m2/s", r"(umol|µmol|μmol)"), ("mg/L", r"mg/l"), ("ug/L", r"(ug/l|µg/l|μg/l)"),
    ("L/min", r"(l/min|lpm)"), ("L/h", r"(l/h\b|lph)"), ("m3/h", r"m3/h"), ("gal/min", r"(gal/min|gpm)"),
    ("mm", r"\bmm\b"), ("cm", r"\bcm\b"), ("in", r"(\binch|\bin\b)"),
]


def _match_variable(header: str) -> str | None:
    words = re.sub(r"[^a-z0-9.]+", " ", header.lower()).strip()
    padded = f" {words} "
    for variable, keywords in _VARIABLE_RULES:
        for kw in keywords:
            if f" {kw} " in padded or (len(kw) > 3 and kw in words):
                return variable
    return None


def _match_unit(header: str, variable: str) -> str | None:
    from .units import UNITS

    allowed = UNITS[VARIABLES[variable].dimension]
    low = header.lower()
    for unit, pattern in _UNIT_RULES:
        if unit in allowed and re.search(pattern, low):
            return unit
    return None


def suggest_mapping(df: pd.DataFrame, timezone: str, chamber_id: str) -> tuple[dict[str, Any], list[str]]:
    """Return ``(mapping, notes)`` for a wide export.

    The time column is the first column whose values all parse as timestamps.
    ``notes`` lists assumed units and columns that matched no variable.
    """
    notes: list[str] = []
    time_column = None
    for column in df.columns:
        if pd.api.types.is_numeric_dtype(df[column]):
            continue
        try:
            pd.to_datetime(df[column])
        except (ValueError, TypeError):
            continue
        time_column = column
        break
    if time_column is None:
        raise ValueError("no timestamp column found")
    columns: dict[str, dict[str, str]] = {}
    for column in df.columns:
        if column == time_column:
            continue
        variable = _match_variable(column)
        if variable is None:
            notes.append(f"column {column!r} matched no variable and was left out")
            continue
        unit = _match_unit(column, variable)
        if unit is None:
            unit = VARIABLES[variable].unit
            notes.append(f"column {column!r}: no unit in the header, assumed {unit}")
        columns[column] = {"variable": variable, "unit": unit}
    mapping = {"time": {"column": time_column, "timezone": timezone}, "chamber_id": chamber_id, "columns": columns}
    return mapping, notes
