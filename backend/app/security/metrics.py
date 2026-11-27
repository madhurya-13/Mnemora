"""Minimal, dependency-free metrics registry.

Counters and latency histograms are kept in memory for the process lifetime and
exposed by the monitoring endpoints in both JSON and Prometheus text format.
This is deliberately not a scraping agent: no extra infrastructure is required
for the single-process deployment MNEMORA targets.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Iterable

_LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


class MetricsRegistry:
    def __init__(self) -> None:
        self._counters: dict[str, float] = defaultdict(float)
        self._histograms: dict[str, dict[str, object]] = {}
        self._gauges: dict[str, float] = {}
        self._lock = threading.Lock()

    def increment(self, name: str, value: float = 1.0, **labels: str) -> None:
        key = _key(name, labels)
        with self._lock:
            self._counters[key] += value

    def observe(self, name: str, value: float, **labels: str) -> None:
        key = _key(name, labels)
        with self._lock:
            entry = self._histograms.get(key)
            if entry is None:
                entry = {
                    "count": 0,
                    "sum": 0.0,
                    "buckets": {bound: 0 for bound in _LATENCY_BUCKETS},
                }
                self._histograms[key] = entry
            entry["count"] = int(entry["count"]) + 1
            entry["sum"] = float(entry["sum"]) + value
            buckets = entry["buckets"]
            assert isinstance(buckets, dict)
            for bound in _LATENCY_BUCKETS:
                if value <= bound:
                    buckets[bound] = int(buckets[bound]) + 1

    def gauge(self, name: str, value: float, **labels: str) -> None:
        with self._lock:
            self._gauges[_key(name, labels)] = float(value)

    def counters(self) -> dict[str, float]:
        with self._lock:
            return dict(self._counters)

    def gauges(self) -> dict[str, float]:
        with self._lock:
            return dict(self._gauges)

    def histogram_snapshot(self) -> dict[str, dict[str, object]]:
        with self._lock:
            return {
                key: {
                    "count": entry["count"],
                    "sum": entry["sum"],
                    "avg": (float(entry["sum"]) / int(entry["count"])) if int(entry["count"]) else 0.0,
                    "buckets": dict(entry["buckets"]),  # type: ignore[arg-type]
                }
                for key, entry in self._histograms.items()
            }

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._histograms.clear()
            self._gauges.clear()

    def render_prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            counters = dict(self._counters)
            histograms = {
                key: {
                    "count": entry["count"],
                    "sum": entry["sum"],
                    "buckets": dict(entry["buckets"]),  # type: ignore[arg-type]
                }
                for key, entry in self._histograms.items()
            }
            gauges = dict(self._gauges)
        for key, value in sorted(counters.items()):
            name, labels = _split(key)
            lines.append(f"{name}_total{labels} {value:g}")
        for key, entry in sorted(histograms.items()):
            name, labels = _split(key)
            for bound, count in sorted(entry["buckets"].items()):  # type: ignore[union-attr]
                merged = _merge(labels, f'le="{bound:g}"')
                lines.append(f"{name}_bucket{merged} {count}")
            merged = _merge(labels, 'le="+Inf"')
            lines.append(f"{name}_bucket{merged} {entry['count']}")
            lines.append(f"{name}_count{labels} {entry['count']}")
            lines.append(f"{name}_sum{labels} {float(entry['sum']):g}")
        for key, value in sorted(gauges.items()):
            name, labels = _split(key)
            lines.append(f"{name}{labels} {value:g}")
        return "\n".join(lines) + ("\n" if lines else "")


def _key(name: str, labels: dict[str, str]) -> str:
    if not labels:
        return name
    parts = ",".join(f'{key}="{value}"' for key, value in sorted(labels.items()))
    return f"{name}{{{parts}}}"


def _split(key: str) -> tuple[str, str]:
    if "{" not in key:
        return key, ""
    name, _, rest = key.partition("{")
    return name, "{" + rest


def _merge(labels: str, extra: str) -> str:
    if not labels:
        return "{" + extra + "}"
    return labels[:-1] + "," + extra + "}"


metrics = MetricsRegistry()


def counter_names(prefix: str) -> Iterable[str]:
    return (name for name in metrics.counters() if name.startswith(prefix))
