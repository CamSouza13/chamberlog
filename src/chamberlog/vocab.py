"""Controlled vocabulary: variable names, canonical units, and plausibility bounds.

The bounds are wide limits chosen to catch unit mistakes and sensor faults.
They are not agronomic targets. A value outside them is flagged ``suspect``.
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Variable", "VARIABLES", "QC_FLAGS", "COLUMNS"]

COLUMNS = ("time", "chamber_id", "variable", "value", "unit", "sensor_id", "qc")
QC_FLAGS = ("good", "suspect", "missing")


@dataclass(frozen=True)
class Variable:
    name: str
    unit: str
    dimension: str
    low: float
    high: float
    description: str


_V = [
    Variable("air_temperature", "degC", "temperature", -20.0, 60.0, "Air temperature"),
    Variable("water_temperature", "degC", "temperature", 0.0, 60.0, "Nutrient solution or water temperature"),
    Variable("relative_humidity", "percent", "fraction", 0.0, 100.0, "Relative humidity"),
    Variable("co2", "ppm", "fraction", 0.0, 100000.0, "Carbon dioxide mole fraction"),
    Variable("o2", "percent", "fraction", 0.0, 100.0, "Oxygen mole fraction"),
    Variable("ppfd", "umol/m2/s", "photon_flux", 0.0, 3000.0, "Photosynthetic photon flux density"),
    Variable("pressure", "kPa", "pressure", 0.0, 200.0, "Absolute air pressure"),
    Variable("vpd", "kPa", "pressure", 0.0, 20.0, "Vapor pressure deficit"),
    Variable("ec", "mS/cm", "conductivity", 0.0, 20.0, "Electrical conductivity of the nutrient solution"),
    Variable("ph", "pH", "ph", 0.0, 14.0, "pH of the nutrient solution"),
    Variable("dissolved_oxygen", "mg/L", "concentration", 0.0, 50.0, "Dissolved oxygen in the nutrient solution"),
    Variable("tan", "mg/L", "concentration", 0.0, 100.0, "Total ammonia nitrogen"),
    Variable("nitrite_n", "mg/L", "concentration", 0.0, 100.0, "Nitrite nitrogen"),
    Variable("nitrate_n", "mg/L", "concentration", 0.0, 2000.0, "Nitrate nitrogen"),
    Variable("alkalinity", "mg/L", "concentration", 0.0, 1000.0, "Alkalinity as calcium carbonate"),
    Variable("flow_rate", "L/min", "flow", 0.0, 100000.0, "Water flow rate"),
    Variable("water_level", "cm", "length", 0.0, 2000.0, "Water level"),
]
VARIABLES: dict[str, Variable] = {v.name: v for v in _V}
