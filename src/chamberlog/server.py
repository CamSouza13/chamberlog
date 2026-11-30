"""Telemetry service: ingest readings over HTTP, store them, report and alert.

    CHAMBERLOG_TOKEN=... chamberlog serve --db chamber.sqlite --limits limits.json

Standard library only. Endpoints:

    GET  /health               liveness check, no authentication
    POST /api/readings         store readings (JSON body, see ``Store.ingest``)
    GET  /api/readings.csv     canonical CSV; query: chamber, start, end
    GET  /api/alerts           limit alerts as JSON; query: chamber, since
    GET  /report               HTML operator report; query: chamber, hours

Every endpoint except /health needs the shared token, sent either as
``Authorization: Bearer <token>`` or as the password of HTTP Basic
authentication (any user name), which lets a browser open /report.

The server speaks plain HTTP and binds to 127.0.0.1 by default. Put it behind
a TLS-terminating reverse proxy before exposing it to a network.
"""
from __future__ import annotations

import base64
import datetime as dt
import hmac
import io
import json
import math
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping
from urllib.parse import parse_qs, urlparse

import pandas as pd

from .report import render_html, summarize
from .vocab import COLUMNS, VARIABLES

__all__ = ["Store", "make_server", "MAX_BODY_BYTES"]

MAX_BODY_BYTES = 65536
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    time TEXT NOT NULL, chamber_id TEXT NOT NULL, variable TEXT NOT NULL, value REAL,
    unit TEXT NOT NULL, sensor_id TEXT NOT NULL, qc TEXT NOT NULL,
    PRIMARY KEY (time, chamber_id, variable, sensor_id));
CREATE TABLE IF NOT EXISTS alerts (
    time TEXT NOT NULL, chamber_id TEXT NOT NULL, variable TEXT NOT NULL, value REAL NOT NULL,
    bound TEXT NOT NULL, bound_value REAL NOT NULL,
    PRIMARY KEY (time, chamber_id, variable, bound));
CREATE INDEX IF NOT EXISTS readings_chamber_time ON readings (chamber_id, time);
"""


def _parse_time(text: str) -> str:
    try:
        return dt.datetime.strptime(text, _TIME_FORMAT).strftime(_TIME_FORMAT)
    except (TypeError, ValueError):
        raise ValueError("time must be UTC ISO 8601, YYYY-MM-DDTHH:MM:SSZ") from None


class Store:
    """SQLite store for canonical readings and limit alerts."""

    def __init__(self, path: str, limits: Mapping[str, Mapping[str, float]] | None = None):
        self.limits = {k: dict(v) for k, v in (limits or {}).items()}
        unknown = sorted(set(self.limits) - set(VARIABLES))
        if unknown:
            raise ValueError(f"limits name unknown variables: {unknown}")
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        with self._lock:
            self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def ingest(self, payload: Mapping[str, Any], now: dt.datetime | None = None) -> dict[str, Any]:
        """Store one message.

        payload : ``chamber_id`` (required), ``sensor_id`` (default
            ``"node"``), ``time`` (UTC ISO 8601; the server clock is used when
            absent, for nodes without a clock), and ``readings``, a mapping of
            vocabulary variable to a number in the canonical unit, or null
            for a failed read.

        Values outside the plausible range of the variable are stored with
        qc ``suspect``. Good values outside the configured limits create an
        alert. A repeated message is ignored, so a node can retry safely.
        """
        if not isinstance(payload, Mapping):
            raise ValueError("body must be a JSON object")
        chamber = str(payload.get("chamber_id", "")).strip()
        if not chamber:
            raise ValueError("chamber_id is required")
        sensor = str(payload.get("sensor_id", "node")).strip() or "node"
        if payload.get("time") is None:
            time = (now or dt.datetime.now(dt.timezone.utc)).strftime(_TIME_FORMAT)
        else:
            time = _parse_time(payload["time"])
        readings = payload.get("readings")
        if not isinstance(readings, Mapping) or not readings:
            raise ValueError("readings must be a non-empty object")
        unknown = sorted(set(readings) - set(VARIABLES))
        if unknown:
            raise ValueError(f"unknown variables: {unknown}")
        rows, alerts = [], []
        for name, raw in readings.items():
            var = VARIABLES[name]
            if raw is None or (isinstance(raw, float) and not math.isfinite(raw)):
                rows.append((time, chamber, name, None, var.unit, sensor, "missing"))
                continue
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValueError(f"{name}: value must be a number or null")
            value = float(raw)
            qc = "suspect" if value < var.low or value > var.high else "good"
            rows.append((time, chamber, name, value, var.unit, sensor, qc))
            lim = self.limits.get(name, {})
            if qc == "good" and "low" in lim and value < lim["low"]:
                alerts.append((time, chamber, name, value, "low", float(lim["low"])))
            if qc == "good" and "high" in lim and value > lim["high"]:
                alerts.append((time, chamber, name, value, "high", float(lim["high"])))
        with self._lock, self._db:
            stored = self._db.executemany("INSERT OR IGNORE INTO readings VALUES (?,?,?,?,?,?,?)", rows).rowcount
            self._db.executemany("INSERT OR IGNORE INTO alerts VALUES (?,?,?,?,?,?)", alerts)
        return {"time": time, "stored": stored, "duplicates": len(rows) - stored,
                "alerts": [{"variable": a[2], "value": a[3], "bound": a[4], "limit": a[5]} for a in alerts]}

    def readings(self, chamber: str | None = None, start: str | None = None, end: str | None = None) -> pd.DataFrame:
        """Canonical table, ordered by time."""
        where, args = [], []
        for clause, value in (("chamber_id = ?", chamber), ("time >= ?", start and _parse_time(start)),
                              ("time <= ?", end and _parse_time(end))):
            if value:
                where.append(clause)
                args.append(value)
        sql = "SELECT time, chamber_id, variable, value, unit, sensor_id, qc FROM readings"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY time, chamber_id, variable, sensor_id", args).fetchall()
        return pd.DataFrame(rows, columns=list(COLUMNS))

    def alerts(self, chamber: str | None = None, since: str | None = None) -> list[dict[str, Any]]:
        where, args = [], []
        if chamber:
            where.append("chamber_id = ?")
            args.append(chamber)
        if since:
            where.append("time >= ?")
            args.append(_parse_time(since))
        sql = "SELECT time, chamber_id, variable, value, bound, bound_value FROM alerts"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY time DESC, variable", args).fetchall()
        return [dict(zip(("time", "chamber_id", "variable", "value", "bound", "limit"), r)) for r in rows]

    def chambers(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT DISTINCT chamber_id FROM readings ORDER BY 1")]


def _authorized(header: str | None, token: str) -> bool:
    if not header:
        return False
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer":
        supplied = value.strip()
    elif scheme.lower() == "basic":
        try:
            supplied = base64.b64decode(value.strip(), validate=True).decode("utf-8").partition(":")[2]
        except (ValueError, UnicodeDecodeError):
            return False
    else:
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), token.encode("utf-8"))


def make_server(store: Store, token: str, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    """Build the HTTP server. ``token`` must be at least 16 characters."""
    if len(token) < 16:
        raise ValueError("the token must be at least 16 characters")

    class Handler(BaseHTTPRequestHandler):
        server_version = "chamberlog"

        def log_message(self, fmt: str, *args: Any) -> None:  # keep the token and bodies out of logs
            pass

        def _send(self, status: int, body: bytes, content_type: str, extra: Mapping[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj: Any, extra: Mapping[str, str] | None = None) -> None:
            self._send(status, json.dumps(obj).encode("utf-8"), "application/json", extra)

        def _guard(self) -> bool:
            if _authorized(self.headers.get("Authorization"), token):
                return True
            self._json(401, {"error": "authentication required"}, {"WWW-Authenticate": 'Basic realm="chamberlog"'})
            return False

        def do_GET(self) -> None:
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/health":
                self._json(200, {"status": "ok"})
                return
            if not self._guard():
                return
            try:
                if url.path == "/api/readings.csv":
                    buf = io.StringIO()
                    store.readings(q.get("chamber"), q.get("start"), q.get("end")).to_csv(buf, index=False, lineterminator="\n")
                    self._send(200, buf.getvalue().encode("utf-8"), "text/csv; charset=utf-8")
                elif url.path == "/api/alerts":
                    self._json(200, {"alerts": store.alerts(q.get("chamber"), q.get("since"))})
                elif url.path == "/report":
                    hours = float(q.get("hours", "24"))
                    if not 0 < hours <= 24 * 366:
                        raise ValueError("hours must be between 0 and 8784")
                    start = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime(_TIME_FORMAT)
                    df = store.readings(q.get("chamber"), start)
                    if df.empty:
                        self._json(404, {"error": "no readings in the requested window"})
                        return
                    title = f"{q.get('chamber') or 'All chambers'}: last {hours:g} h"
                    self._send(200, render_html(summarize(df, store.limits or None), title).encode("utf-8"), "text/html; charset=utf-8")
                else:
                    self._json(404, {"error": "not found"})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})

        def do_POST(self) -> None:
            if urlparse(self.path).path != "/api/readings":
                self._json(404, {"error": "not found"})
                return
            if not self._guard():
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._json(411, {"error": "Content-Length is required"})
                return
            if length <= 0 or length > MAX_BODY_BYTES:
                self._json(413, {"error": f"body must be 1 to {MAX_BODY_BYTES} bytes"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                self._json(201, store.ingest(payload))
            except (ValueError, UnicodeDecodeError) as exc:
                self._json(400, {"error": str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else "body is not valid JSON"})

    return ThreadingHTTPServer((host, port), Handler)


def serve(db: str, limits_path: str | None, host: str, port: int) -> int:
    token = os.environ.get("CHAMBERLOG_TOKEN", "")
    if len(token) < 16:
        print("Set CHAMBERLOG_TOKEN to a secret of at least 16 characters.")
        return 2
    limits = None
    if limits_path:
        with open(limits_path, encoding="utf-8") as fh:
            limits = json.load(fh)
    store = Store(db, limits)
    server = make_server(store, token, host, port)
    print(f"chamberlog listening on http://{host}:{server.server_address[1]} (database {db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()
    return 0
