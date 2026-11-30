"""Unit conversion to the canonical unit of each dimension."""
from __future__ import annotations

import numpy as np

__all__ = ["convert", "UNITS"]

# dimension -> unit -> (scale, offset) such that base = value * scale + offset
UNITS: dict[str, dict[str, tuple[float, float]]] = {
    "temperature": {"degC": (1.0, 0.0), "degF": (5.0 / 9.0, -160.0 / 9.0), "K": (1.0, -273.15)},
    "fraction": {"percent": (1.0, 0.0), "fraction": (100.0, 0.0), "ppm": (1e-4, 0.0)},
    "pressure": {"kPa": (1.0, 0.0), "Pa": (1e-3, 0.0), "hPa": (0.1, 0.0), "mbar": (0.1, 0.0),
                 "bar": (100.0, 0.0), "psi": (6.894757293168, 0.0), "atm": (101.325, 0.0)},
    "conductivity": {"mS/cm": (1.0, 0.0), "uS/cm": (1e-3, 0.0), "dS/m": (1.0, 0.0)},
    "photon_flux": {"umol/m2/s": (1.0, 0.0)},
    "ph": {"pH": (1.0, 0.0)},
    "concentration": {"mg/L": (1.0, 0.0), "g/m3": (1.0, 0.0), "ug/L": (1e-3, 0.0), "g/L": (1000.0, 0.0)},
    "flow": {"L/min": (1.0, 0.0), "L/h": (1.0 / 60.0, 0.0), "L/s": (60.0, 0.0), "m3/h": (1000.0 / 60.0, 0.0),
             "gal/min": (3.785411784, 0.0)},
    "length": {"cm": (1.0, 0.0), "mm": (0.1, 0.0), "m": (100.0, 0.0), "in": (2.54, 0.0)},
}


def convert(value, from_unit: str, to_unit: str, dimension: str):
    """Convert ``value`` between two units of one dimension. Accepts arrays."""
    table = UNITS.get(dimension)
    if table is None:
        raise ValueError(f"unknown dimension {dimension!r}")
    for unit in (from_unit, to_unit):
        if unit not in table:
            raise ValueError(f"unit {unit!r} is not defined for {dimension} (known: {sorted(table)})")
    s1, o1 = table[from_unit]
    s2, o2 = table[to_unit]
    return (np.asarray(value, dtype=float) * s1 + o1 - o2) / s2
