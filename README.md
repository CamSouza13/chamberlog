# chamberlog

A common format, converter, and validator for growth chamber telemetry.

Status: version 0.1.0. Not published to PyPI. The format is a proposal and has not been reviewed or adopted by any other group.

## Why

Chamber controllers export wide tables with their own column names, units, and local timestamps. Records from two chambers cannot be compared or pooled until those are reconciled. `chamberlog` defines one long format and converts wide exports into it.

## Canonical format

One row per reading.

| Column | Content |
|---|---|
| `time` | UTC, ISO 8601, `YYYY-MM-DDTHH:MM:SSZ` |
| `chamber_id` | Chamber identifier |
| `variable` | Name from the controlled vocabulary |
| `value` | Number in the canonical unit |
| `unit` | Canonical unit of the variable |
| `sensor_id` | Sensor identifier, may be empty |
| `qc` | `good`, `suspect`, or `missing` |

## Vocabulary

| Variable | Unit | Accepted source units |
|---|---|---|
| `air_temperature`, `water_temperature` | degC | degC, degF, K |
| `relative_humidity` | percent | percent, fraction |
| `co2` | ppm | ppm, percent, fraction |
| `o2` | percent | percent, fraction, ppm |
| `ppfd` | umol/m2/s | umol/m2/s |
| `pressure`, `vpd` | kPa | kPa, Pa, hPa, mbar, bar, psi, atm |
| `ec` | mS/cm | mS/cm, uS/cm, dS/m |
| `ph` | pH | pH |
| `dissolved_oxygen`, `tan`, `nitrite_n`, `nitrate_n`, `alkalinity` | mg/L | mg/L, g/m3, ug/L, g/L |
| `flow_rate` | L/min | L/min, L/h, L/s, m3/h, gal/min |
| `water_level` | cm | cm, mm, m, in |

Each variable has wide plausibility bounds. A reading outside them is kept and flagged `suspect`. The bounds exist to catch unit mistakes and sensor faults and are not agronomic targets.

## Use

```
pip install -e ".[test]"
python -m chamberlog convert examples/controller_export.csv examples/mapping.json -o canonical.csv --vpd
python -m chamberlog validate canonical.csv
python -m chamberlog variables
```

The mapping file names the time column and its time zone, the chamber, and the variable and unit of each source column. See `examples/mapping.json`.

A first draft of the mapping can be generated from the column headers:

```
python -m chamberlog suggest export.csv --timezone America/Los_Angeles --chamber GC-01 -o mapping.json
```

The command matches header text against keyword rules, reports every unit it had to assume, and leaves out columns it does not recognize. Review the file before converting.

```python
import pandas as pd, json, chamberlog as cl

mapping = json.load(open("examples/mapping.json"))
df = cl.from_wide(pd.read_csv("examples/controller_export.csv"), mapping)
df = cl.add_vpd(df)
cl.validate(df)          # [] when valid
cl.to_wide(df, include_suspect=False)
```

Naive timestamps are localized to the mapped time zone and converted to UTC. A timestamp inside a daylight-saving gap or overlap raises an error, because the file does not define its UTC time.

Vapor pressure deficit uses the saturation vapor pressure of Allen et al. (1998), equation 11: 0.6108 exp(17.27 T / (T + 237.3)) kPa.

## Operator report

```
python -m chamberlog report canonical.csv -o report.html --limits examples/limits.json
python -m chamberlog report canonical.csv -o report.html --leak-variable co2 --leak-ambient 420
```

The report is one self-contained HTML page. For each chamber and variable it gives the latest, mean, minimum, and maximum of the good readings, counts of suspect and missing readings, and a trend line. It raises alerts for readings outside the operating limits in `limits.json`, for a missing or suspect share above 5 percent, and for gaps longer than three times the median interval. With the leak options it fits an exchange rate to a tracer decay.

## Telemetry service

```
CHAMBERLOG_TOKEN=$(openssl rand -hex 24) chamberlog serve --db chamber.sqlite --limits examples/limits.json
```

A small HTTP service on the standard library and SQLite. Sensor nodes post readings, and operators fetch data, alerts, and reports.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness check, no authentication |
| `POST /api/readings` | Store one message: `{"chamber_id", "sensor_id", "time", "readings": {variable: value}}` |
| `GET /api/readings.csv` | Canonical CSV. Query: `chamber`, `start`, `end` |
| `GET /api/alerts` | Readings outside the configured limits. Query: `chamber`, `since` |
| `GET /report` | The operator report for the last `hours` (default 24) |

Values are sent in the canonical unit of each variable. `time` may be omitted by a node without a clock, and the server stamps the message. A repeated message is ignored, so a node can retry safely. Values outside the plausible range of a variable are stored as `suspect` and raise no alert.

Every endpoint except `/health` needs the token, as `Authorization: Bearer <token>` or as the password of HTTP Basic authentication. The server speaks plain HTTP and listens on 127.0.0.1 by default. Put it behind a reverse proxy with TLS before any network use. It has one shared token, no user accounts, and no outbound notifications.

## Limits

- No vendor-specific importers are included, because no vendor export format was verified. Conversion is driven by a mapping file, which `suggest` can draft from column headers. The example export is synthetic and matches no real controller.
- The vocabulary covers 17 variables for air and water. Light spectrum, airflow, irrigation volume, and actuator states are not covered.
- The report is a static file built from one log. It does not read live data.
- There is no resampling, gap filling, or sensor drift correction.

## Reference

Allen, R. G., Pereira, L. S., Raes, D., and Smith, M. 1998. Crop evapotranspiration: Guidelines for computing crop water requirements. FAO Irrigation and Drainage Paper 56. FAO, Rome.

## License

MIT.
