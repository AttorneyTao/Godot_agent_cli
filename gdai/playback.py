"""Validate small, declarative playback programs before starting the engine."""

import json
import math
import os
import tempfile
from pathlib import Path

from .assets import dimensions
from .core import PACKAGE, Failure, compact, read_json, require, res


def fields(values):
    result = [k for value in values for k in value.split(",") if k]
    require(result and len(set(result)) == len(result), "Expected unique property names")
    return result


def pos(p):
    return (
        isinstance(p, list)
        and len(p) == 2
        and all(type(n) in (float, int) and math.isfinite(n) for n in p)
    )


def count(n, limit=1_000_000):
    require(type(n) is int and 0 < n <= limit, f"Expected a count from 1 to {limit}")
    return n


INPUTS = {
    "action",
    "key",
    "click",
    "click_node",
    "drag",
    "wheel",
    "joy_button",
    "joy_axis",
    "motion",
}


def event(e):
    require(isinstance(e, dict), "Expected input event")
    keys = set(e) & INPUTS
    if not keys and "position" in e and "button" in e:
        e = {**e, "click": e["position"]}
        del e["position"]
        keys = {"click"}
    require(len(keys) == 1, "Expected one input operation")
    kind = keys.pop()
    value = e[kind]
    extras = {
        "action": ["pressed"],
        "key": ["pressed"],
        "drag": ["duration", "button"],
        "click": ["button", "pressed", "double"],
        "click_node": ["button", "pressed", "double"],
        "motion": ["relative"],
        "wheel": ["position"],
        "joy_button": ["pressed", "device"],
        "joy_axis": ["value", "device"],
    }[kind]
    require(set(e) <= {kind, *extras}, "Unexpected input field")
    for k in ["pressed", "double"]:
        if k in e:
            require(type(e[k]) is bool, "Expected boolean " + k)
    if kind in ("key", "action", "click_node"):
        require(isinstance(value, str) and value, "Empty input name")
    if kind == "action":
        require("pressed" in e, "Actions require pressed")
    if kind in ("motion", "click"):
        require(pos(value), "Expected [x,y]")
    if "relative" in e:
        require(pos(e["relative"]), "Invalid relative motion")
    if kind == "wheel":
        require(
            type(value) is int and 0 < abs(value) <= 100 and pos(e.get("position", [0, 0])),
            "Invalid wheel",
        )
    if kind in ("joy_button", "joy_axis"):
        require(
            type(value) is int and 0 <= value < 128 and type(e.get("device", 0)) is int,
            "Invalid joystick event",
        )
        if kind == "joy_axis":
            require(
                type(e.get("value")) in (int, float) and abs(e["value"]) <= 1, "Invalid axis value"
            )
    require(e.get("button", "left") in ["left", "right", "middle"], "Bad button")
    if kind != "drag":
        return [(0, e)]
    require(
        isinstance(value, list) and len(value) == 2 and all(map(pos, value)), "Expected [from,to]"
    )
    n = count(e.get("duration", 10), 10000)
    start, end = value
    b = e.get("button", "left")
    out = [(0, {"click": start, "pressed": True, "button": b})]
    diff = [(y - x) / n for x, y in zip(start, end)]
    for i in range(1, n + 1):
        out.append(
            (i, {"motion": [x + i * d for x, d in zip(start, diff)], "relative": diff, "held": b})
        )
    return out + [(n, {"click": end, "pressed": False, "button": b})]


def events(raw, frames):
    result = {}
    items = read_json(raw)
    require(isinstance(items, list), "Expected list of input events")
    for e in items:
        require(isinstance(e, dict) and type(e.get("frame")) is int, "Expected integer frame")
        frame = e.pop("frame")
        for dt, item in event(e):
            require(0 <= frame + dt < frames, "Input outside playback range", frame=frame + dt)
            result.setdefault(str(frame + dt), []).append(item)
    return result


def output(name, force):
    path = Path(name).expanduser().resolve()
    require(not path.exists() or (force and path.is_file()), "Output exists", path=str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def scenario(root, o):
    spec = read_json(o.spec)
    require(
        isinstance(spec, dict)
        and set(spec)
        <= {
            "scene",
            "fps",
            "steps",
            "resolution",
            "stop_on_failure",
            "display",
            "failure_screenshot",
        },
        "Bad scenario fields",
    )
    base = Path(o.out_dir or ".").resolve()
    job = {
        "steps": [],
        "render": o.display,
        "scene": res(root, spec["scene"]) if spec.get("scene") else "",
        "fps": count(spec.get("fps", o.fps)),
        "stop": spec.get("stop_on_failure", True),
    }
    for x in ["stop_on_failure", "display", "failure_screenshot"]:
        require(type(spec.get(x, False)) is bool, "Expected boolean " + x)
    if spec.get("resolution"):
        job["size"] = dimensions(spec["resolution"])
    if spec.get("display"):
        job["render"] = True
    if spec.get("failure_screenshot"):
        job["render"] = True
        job["failure_dir"] = str(base)
        base.mkdir(parents=True, exist_ok=True)
    total = 0
    targets = set()

    def compile_steps(steps, depth):
        nonlocal total
        require(isinstance(steps, list) and steps and depth < 9, "Invalid or deeply nested steps")
        for step in steps:
            require(isinstance(step, dict) and step, "Expected a step object")
            if "repeat" in step:
                require(set(step) == {"repeat", "steps"}, "Expected repeat and steps")
                for _ in range(count(step["repeat"], 10000)):
                    compile_steps(step["steps"], depth + 1)
                continue
            if INPUTS.intersection(step) or "button" in step:
                for delay, e in event(step):
                    if delay and "motion" in e:
                        job["steps"].append({"wait_frames": 1})
                        total += 1
                    job["steps"].append({"input": e})
            else:
                require(len(step) == 1, "Expected one operation per step")
                key, v = next(iter(step.items()))
                if key == "wait_frames":
                    total += count(v)
                elif key == "screenshot":
                    require(isinstance(v, str) and v.endswith(".png"), "Expected a PNG path")
                    path = (base / v).resolve()
                    require(
                        path.is_relative_to(base) and path not in targets,
                        "Duplicate or escaping screenshot",
                        path=v,
                    )
                    targets.add(path)
                    job["render"] = True
                    v = output(path, o.force)
                elif key in ("read", "sample", "assert", "assert_delta", "wait_until"):
                    require(
                        isinstance(v, dict) and isinstance(v.get("node", "."), str),
                        "Expected a node query",
                    )
                    allowed = {"node"}
                    if key in ("read", "sample"):
                        allowed.add("props")
                        require(
                            isinstance(v.get("props"), list)
                            and all(isinstance(n, str) for n in v["props"]),
                            "Expected props",
                        )
                        v["props"] = fields(v["props"])
                        if key == "sample":
                            allowed.update(("frames", "every"))
                            total += count(v.get("frames"))
                            count(v.get("every", 1))
                    else:
                        ops = {"equals", "not_equals", "gt", "lt", "gte", "lte", "near"}
                        allowed.update(ops | {"property", "tolerance"})
                        require(
                            isinstance(v.get("property"), str) and len(set(v) & ops) == 1,
                            "Expected property and a single comparison",
                        )
                        require(
                            type(v.get("tolerance", 0)) in (int, float)
                            and v.get("tolerance", 0) >= 0,
                            "Bad tolerance",
                        )
                        if key == "wait_until":
                            allowed.add("timeout")
                            total += count(v.get("timeout", 120))
                        if key == "assert_delta":
                            allowed.add("frames")
                            total += count(v.get("frames", 1))
                    require(set(v) <= allowed, "Unrecognized fields in " + key)
                else:
                    raise Failure("Unknown scenario operation", step=key)
                job["steps"].append({key: v})
            require(len(job["steps"]) <= 20000 and total <= 1000000, "Scenario too large")

    compile_steps(spec.get("steps"), 0)
    return job


def drive(engine, o, job, movie=None):
    job.setdefault("render", False)
    job.setdefault("fps", getattr(o, "fps", 60))
    job.setdefault("scene", res(engine.root, o.scene) if getattr(o, "scene", None) else "")
    job.update(limit=o.limit, offset=o.offset)
    if getattr(o, "resolution", None):
        job["size"] = dimensions(o.resolution)
    if "size" in job:
        require(
            max(job["size"]) <= 16384 and math.prod(job["size"]) <= 33554432, "Resolution too large"
        )
    if "frames" in job:
        count(job["frames"])
        job["events"] = events(o.inputs, job["frames"])
    with tempfile.TemporaryDirectory(prefix="gdai-drive-") as d:
        p = Path(d)
        job["done"] = str(p / "done")
        req = p / "job.json"
        req.write_text(compact(job), encoding="utf8")
        args = ["--disable-vsync", "--script", str(PACKAGE / "engine" / "capture.gd")]
        if not job.get("profile"):
            args += ["--fixed-fps", str(job["fps"])]
        if job.get("offscreen"):
            args += ["--disable-render-loop"]
        if "size" in job:
            args += ["--resolution", "{}x{}".format(*job["size"])]
        args += ["--write-movie", str(movie)] if movie else ["--audio-driver", "Dummy"]
        engine.run(
            args + ["--", *o.user_args],
            display=job["render"],
            extra_env={"GDAI_CAPTURE_JOB": str(req)},
        )
        if not os.path.isfile(job["done"]):
            raise Failure("Scene exited before frame sequence completed", 4)
        answer = json.loads(Path(job["done"]).read_text(encoding="utf8"))
        if "error" in answer:
            raise Failure(answer.pop("error"), 4, **answer)
        return answer


def frames(raw, positive=False):
    seq = [int(n) for n in raw.split(",")]
    require(
        seq and min(seq) >= int(positive) and sorted(set(seq)) == seq,
        "Expected increasing frame numbers",
    )
    return seq


def probe(engine, o):
    job = {"render": o.display, "frames": o.frames, "at": o.at, "props": o.props, "depth": o.depth}
    if o.at_frames:
        seq = frames(o.at_frames, True)
        job.update(samples=seq, frames=seq[-1], props=fields(o.props))
    else:
        job["live"] = True
    return drive(engine, o, job)
