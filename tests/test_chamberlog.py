import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import chamberlog as cl
from chamberlog.__main__ import main

EX = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def mapping():
    return json.loads((EX / "mapping.json").read_text())


@pytest.fixture
def canonical(mapping):
    return cl.from_wide(pd.read_csv(EX / "controller_export.csv"), mapping)


def get(df, variable, i=0):
    return df[df["variable"] == variable].iloc[i]


@pytest.mark.parametrize("value, src, dst, dim, expected", [
    (212.0, "degF", "degC", "temperature", 100.0),
    (32.0, "degF", "degC", "temperature", 0.0),
    (273.15, "K", "degC", "temperature", 0.0),
    (25.0, "degC", "K", "temperature", 298.15),
    (1013.25, "hPa", "kPa", "pressure", 101.325),
    (1.0, "atm", "kPa", "pressure", 101.325),
    (14.5037738, "psi", "kPa", "pressure", 100.0),
    (1800.0, "uS/cm", "mS/cm", "conductivity", 1.8),
    (0.04, "percent", "ppm", "fraction", 400.0),
    (0.21, "fraction", "percent", "fraction", 21.0),
])
def test_unit_conversion(value, src, dst, dim, expected):
    assert float(cl.convert(value, src, dst, dim)) == pytest.approx(expected, rel=1e-7, abs=1e-9)


def test_unknown_unit_is_rejected():
    with pytest.raises(ValueError):
        cl.convert(1.0, "furlong", "kPa", "pressure")


def test_canonical_table_is_valid(canonical):
    assert list(canonical.columns) == list(cl.COLUMNS)
    assert cl.validate(canonical) == []
    assert len(canonical) == 4 * 7


def test_time_is_converted_to_utc(canonical):
    # 12:00 Pacific Daylight Time on 1 July is 19:00 UTC.
    assert canonical["time"].min() == "2026-07-01T19:00:00Z"


def test_values_are_converted_to_canonical_units(canonical):
    assert get(canonical, "air_temperature")["value"] == pytest.approx(25.0)
    assert get(canonical, "air_temperature")["unit"] == "degC"
    assert get(canonical, "ec")["value"] == pytest.approx(1.8)
    assert get(canonical, "pressure")["value"] == pytest.approx(101.32)


def test_missing_and_suspect_readings_are_flagged(canonical):
    co2 = canonical[canonical["variable"] == "co2"]
    assert list(co2["qc"]) == ["good", "good", "missing", "good"]
    temp = canonical[canonical["variable"] == "air_temperature"]
    assert list(temp["qc"]) == ["good", "good", "good", "suspect"]  # 780 degF typo


def test_saturation_vapor_pressure_matches_fao56_formula():
    assert float(cl.saturation_vapor_pressure(0.0)) == pytest.approx(0.6108)
    assert float(cl.saturation_vapor_pressure(20.0)) == pytest.approx(0.6108 * np.exp(17.27 * 20 / 257.3))
    assert float(cl.saturation_vapor_pressure(20.0)) == pytest.approx(2.338, abs=0.001)


def test_vpd(canonical):
    out = cl.add_vpd(canonical)
    vpd = out[out["variable"] == "vpd"]
    assert len(vpd) == 3  # the suspect temperature reading is excluded
    expected = float(cl.saturation_vapor_pressure(25.0)) * (1 - 0.65)
    assert vpd.iloc[0]["value"] == pytest.approx(expected)
    assert cl.validate(out) == []


def test_wide_round_trip(canonical):
    wide = cl.to_wide(canonical, include_suspect=False)
    assert wide.loc[0, "relative_humidity"] == 65
    assert np.isnan(wide.loc[3, "air_temperature"])


def test_daylight_saving_gap_is_rejected(mapping):
    df = pd.DataFrame({"Timestamp": ["2026-03-08 02:30:00"], "Temp (F)": [70], "RH (%)": [50], "CO2 (ppm)": [400],
                       "PAR": [0], "EC (uS/cm)": [1000], "pH": [6], "Baro (hPa)": [1013]})
    with pytest.raises(Exception):
        cl.from_wide(df, mapping)


def test_validate_reports_problems(canonical):
    bad = canonical.copy()
    bad.loc[0, "unit"] = "degF"
    bad.loc[1, "qc"] = "fine"
    bad.loc[2, "time"] = "2026-07-01 12:00"
    errors = cl.validate(bad)
    assert len(errors) == 3
    assert cl.validate(canonical.drop(columns="qc"))


def test_mapping_errors(mapping):
    df = pd.read_csv(EX / "controller_export.csv")
    m = json.loads(json.dumps(mapping)); m["columns"]["pH"]["variable"] = "acidity"
    with pytest.raises(ValueError, match="unknown variable"):
        cl.from_wide(df, m)
    m = json.loads(json.dumps(mapping)); m["columns"]["Missing"] = {"variable": "ph", "unit": "pH"}
    with pytest.raises(ValueError, match="not found"):
        cl.from_wide(df, m)


def test_cli_round_trip(tmp_path, capsys):
    out = tmp_path / "canonical.csv"
    assert main(["convert", str(EX / "controller_export.csv"), str(EX / "mapping.json"), "-o", str(out), "--vpd"]) == 0
    assert main(["validate", str(out)]) == 0
    assert "0 error(s)" in capsys.readouterr().out
    assert cl.validate(cl.read_csv(out)) == []


def test_suggested_mapping_matches_hand_written_one(mapping):
    df = pd.read_csv(EX / "controller_export.csv")
    suggested, notes = cl.suggest_mapping(df, "America/Los_Angeles", "GC-01")
    assert suggested["time"] == mapping["time"]
    for column, spec in mapping["columns"].items():
        assert suggested["columns"][column]["variable"] == spec["variable"], column
        assert suggested["columns"][column]["unit"] == spec["unit"], column
    assert any("'PAR'" in n and "assumed" in n for n in notes)
    assert any("'pH'" in n and "assumed" in n for n in notes)
    out = cl.from_wide(df, suggested)
    assert cl.validate(out) == []


@pytest.mark.parametrize("header, variable, unit", [
    ("Air Temp (°C)", "air_temperature", "degC"), ("Water Temp [F]", "water_temperature", "degF"),
    ("Humidity %", "relative_humidity", "percent"), ("CO2 ppm", "co2", "ppm"), ("O2 (%)", "o2", "percent"),
    ("Dissolved Oxygen mg/L", "dissolved_oxygen", "mg/L"), ("EC mS/cm", "ec", "mS/cm"),
    ("Pressure kPa", "pressure", "kPa"), ("PPFD (µmol)", "ppfd", "umol/m2/s"), ("VPD kPa", "vpd", "kPa"),
])
def test_header_rules(header, variable, unit):
    df = pd.DataFrame({"when": ["2026-01-01 00:00:00"], header: [1.0]})
    mapping, _ = cl.suggest_mapping(df, "UTC", "X")
    assert mapping["columns"][header] == {"variable": variable, "unit": unit}


def test_unrecognized_columns_are_reported_not_guessed():
    df = pd.DataFrame({"when": ["2026-01-01 00:00:00"], "Fan Speed": [3], "Valve 2": [1]})
    mapping, notes = cl.suggest_mapping(df, "UTC", "X")
    assert mapping["columns"] == {}
    assert len(notes) == 2


def test_cli_suggest(tmp_path, capsys):
    out = tmp_path / "m.json"
    assert main(["suggest", str(EX / "controller_export.csv"), "--timezone", "America/Los_Angeles", "--chamber", "GC-01", "-o", str(out)]) == 0
    assert len(json.loads(out.read_text())["columns"]) == 7
