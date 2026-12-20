"""Reduce time series in the local process. Raw samples are opt-in."""

import csv
import itertools
import json
import math
import statistics
from pathlib import Path

from .core import Failure, compact, read_json, require, window
from .playback import drive, fields, output

METRICS = ["frame_ms", "physics_ms", "memory_bytes", "nodes", "draw_calls"]


def numeric(v):
    return type(v) in (int, float) and math.isfinite(v)


def stats(values):
    ordered = sorted(values)
    return {
        "min": ordered[0],
        "max": ordered[-1],
        "mean": round(statistics.fmean(values), 6),
        **{f"p{x}": ordered[math.ceil(len(values) * x / 100) - 1] for x in [50, 95, 99]},
    }


def summary(ticks, values, rapid, jump):
    changes = [i for i in range(1, len(values)) if values[i] != values[i - 1]]
    gaps = [ticks[b] - ticks[a] for a, b in itertools.pairwise(changes)]
    returns = [
        ticks[b]
        for a, b in itertools.pairwise(changes)
        if ticks[b] - ticks[a] <= rapid and values[b] == values[a - 1]
    ]
    runs = [0, *changes, len(values)]
    spans = [b - a for a, b in itertools.pairwise(runs)]
    row = {
        "changes": len(changes),
        "rapid_changes": sum(x <= rapid for x in gaps),
        "oscillations": len(returns),
        "unchanged_samples": len(values) - 1 - len(changes),
        "longest_run": max(spans),
    }
    row["longest_run_frames"] = max(
        ticks[b - 1] - ticks[a] + 1 for a, b in itertools.pairwise(runs)
    )
    if returns:
        row["oscillation_frames"] = returns[:8]
    if all(map(numeric, values)):
        row.update(stats(values), delta=values[-1] - values[0])
        dist = [abs(b - a) for a, b in itertools.pairwise(values)]
    elif isinstance(values[0], list) and all(
        isinstance(v, list) and len(v) == len(values[0]) and all(map(numeric, v)) for v in values
    ):
        row["delta"] = [y - x for x, y in zip(values[0], values[-1])]
        dist = [math.dist(a, b) for a, b in itertools.pairwise(values)]
    else:
        totals = {}
        for a, b in itertools.pairwise(runs):
            key = values[a] if isinstance(values[a], str) else compact(values[a])
            if len(key) > 100 or len(totals) >= 16:
                break
            totals[key] = totals.get(key, 0) + b - a
        if totals:
            row["samples_by_state"] = totals
        return row
    row["max_jump"] = max(dist, default=0)
    if jump is not None:
        bad = [ticks[i + 1] for i, d in enumerate(dist) if d > jump]
        row.update(discontinuities=len(bad), jump_frames=bad[:8])
    return row


def compare(o):
    require(len(o.reports) == 2, "Expected baseline and current report")
    base, new = [json.loads(Path(p).read_text(encoding="utf8")) for p in o.reports]
    require(
        all(isinstance(x, dict) and isinstance(x.get("metrics"), dict) for x in (base, new)),
        "Expected profile files",
    )
    require(base.get("mode") == new.get("mode"), "Rendering modes differ")
    regressions = {}
    for key in METRICS:
        pair = [x["metrics"].get(key) for x in [base, new]]
        require(
            all(isinstance(x, dict) and numeric(x.get("p95")) for x in pair),
            "Missing p95 for " + key,
        )
        a, b = [x["p95"] for x in pair]
        if b > a * (1 + o.threshold):
            regressions[key] = [a, b]
    if regressions:
        raise Failure("Performance regression", 4, regressions=regressions)
    return {"regressions": {}}


def execute(engine, o):
    profile = o.cmd == "profile"
    if profile:
        require(o.warmup >= 0 and o.threshold >= 0, "Bad warmup/threshold")
        if o.compare:
            return compare(o)
        require(not o.reports, "Use profile compare")
        if o.output:
            output(o.output, False)
        keys = METRICS
        rows = drive(
            engine,
            o,
            {"frames": o.frames, "profile": True, "warmup": o.warmup, "render": o.display},
        )["rows"]
    else:
        require(o.jump is None or o.jump >= 0, "Negative jump")
        if o.raw:
            output(o.raw, False)
        if o.source:
            data = read_json(o.source)
            require(isinstance(data, dict), "Expected object")
            data = data.get("result", data)
            require(
                isinstance(data, dict)
                and isinstance(data.get("fields"), list)
                and data["fields"]
                and data["fields"][0] == "frame"
                and all(isinstance(x, str) for x in data["fields"]),
                "Expected fields starting with frame",
            )
            keys = data["fields"][1:]
            rows = data.get("rows", data.get("items"))
        else:
            keys = fields(o.props)
            require(o.every <= o.frames, "Sampling period exceeds duration")
            rows = drive(
                engine,
                o,
                {
                    "frames": o.frames,
                    "every": o.every,
                    "props": keys,
                    "render": o.display,
                    "at": o.node,
                },
            )["rows"]
    require(
        keys
        and isinstance(rows, list)
        and rows
        and all(isinstance(r, list) and len(r) == len(keys) + 1 and numeric(r[0]) for r in rows),
        "Invalid sample rows",
    )
    ticks = [r[0] for r in rows]
    require(all(b > a for a, b in itertools.pairwise(ticks)), "Expected increasing frame numbers")
    if profile:
        result = {
            "mode": "display" if o.display else "headless",
            "frames": len(rows),
            "metrics": {k: stats([r[i] for r in rows]) for i, k in enumerate(keys, 1)},
        }
        if o.output:
            with open(o.output, "x", encoding="utf8") as f:
                f.write(compact(result) + "\n")
        return result
    if o.raw:
        with open(o.raw, "x", encoding="utf8", newline="") as f:
            if o.raw.endswith(".csv"):
                w = csv.writer(f)
                w.writerow(["frame", *keys])
                w.writerows(rows)
            else:
                f.writelines(compact(dict(zip(["frame", *keys], row))) + "\n" for row in rows)
    data = {k: summary(ticks, [r[i] for r in rows], o.rapid, o.jump) for i, k in enumerate(keys, 1)}
    result = {"samples": len(rows), "span_frames": ticks[-1] - ticks[0], "summary": data}
    if o.raw:
        result["raw"] = o.raw
    if not o.summary:
        result.update(fields=["frame", *keys], **window(o, rows))
    return result
