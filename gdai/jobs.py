"""Project-specific test logic stays in the project. This module schedules and reduces it."""

import itertools
import json
import math
import re
from pathlib import Path

from .core import Engine, Failure, compact, local, read_json, require, res, window
from .index import scope
from .metrics import numeric, stats
from .playback import output


def registry(root, key):
    config = local(root, ".gdai.json")
    data = json.loads(config.read_text(encoding="utf8")) if config.is_file() else {}
    require(
        isinstance(data, dict) and isinstance(data.get(key, {}), dict), "Expected .gdai.json " + key
    )
    return data.get(key, {})


def workflow(root, o, parse, dispatch):
    flows = registry(root, "workflows")
    if o.name == "list":
        return window(o, sorted(flows))
    steps = flows.get(o.name)
    require(isinstance(steps, list) and 0 < len(steps) <= 100, "Expected 1-100 workflow steps")
    plan = []
    for i, spec in enumerate(steps, 1):
        require(isinstance(spec, dict) and isinstance(spec.get("cmd"), str), "Invalid step", step=i)
        cmd = spec["cmd"]
        if cmd == "scenario":
            require(
                isinstance(spec.get("file"), str) and set(spec) == {"cmd", "file"},
                "Expected scenario file",
            )
            args = ["scenario", "run", "@" + str(local(root, spec["file"]))]
        else:
            require(set(spec) <= {"cmd", "args", "changed", "affected"}, "Invalid workflow fields")
            extra = spec.get("args", [])
            require(
                isinstance(extra, list) and all(isinstance(v, str) for v in extra),
                "Expected string array",
            )
            args = cmd.split() + extra
            for flag in ("changed", "affected"):
                if spec.get(flag):
                    args.append("--" + flag)
        require(
            args
            and args[0]
            in {
                "check",
                "test",
                "task",
                "scenario",
                "run",
                "probe",
                "screenshot",
                "trace",
                "profile",
                "capture",
                "compare",
                "atlas",
                "script",
                "resource",
                "input",
                "record",
            },
            "Unsupported workflow command",
            step=i,
        )
        require(not {"--help", "-h"}.intersection(args), "Unexpected help flag")
        child = parse(args)
        require(
            not (
                child.project
                or child.godot
                or child.log
                or child.save_result
                or child.diff
                or child.fields
                or child.max_bytes
                or child.cmd in ["resource set", "resource create"]
            ),
            "Unsupported workflow override",
            step=i,
        )
        child.project = str(root)
        child.godot = o.godot
        child.log = o.log
        child.timeout = o.timeout
        plan.append(child)
    for i, child in enumerate(plan, 1):
        try:
            dispatch(child)
        except Failure as exc:
            exc.info.update(workflow_step=i, command=child.cmd)
            raise
        except (ValueError, OSError) as exc:
            raise Failure(str(exc), 2, workflow_step=i, command=child.cmd) from exc
    return {"steps": len(plan), "passed": len(plan)}


def jobs(root, o):
    tests = registry(root, o.cmd + "s")
    if o.name == "list":
        return window(o, sorted(tests))
    is_test = o.cmd == "test"
    scoped = is_test and (o.affected or o.changed)
    require(o.name or scoped, "Supply a script, test name or --affected")
    if is_test and (not o.name or o.name == "all"):
        require(tests, "Define tests in .gdai.json or pass a .gd path")
        selected = list(tests.items())
    elif o.name in tests:
        selected = [(o.name, tests[o.name])]
    else:
        selected = [(o.name, {"script": o.name})]
    require(not getattr(o, "since", None) or scoped, "Use --since with --changed or --affected")
    affected, info = scope(root, o) if scoped else (None, {})
    runs = []
    for name, spec in selected:
        require(
            isinstance(spec, dict) and set(spec) <= {"script", "args", "display", "fps", "depends"},
            "Expected script and optional args/display/fps/depends",
            test=name,
        )
        path = local(root, spec.get("script"))
        require(path.is_file() and path.suffix == ".gd", "Unknown test or script", test=name)
        args = spec.get("args", [])
        depends = spec.get("depends", [])
        for values in (args, depends):
            require(
                isinstance(values, list) and all(isinstance(s, str) for s in values),
                "Expected list of argument strings",
            )
        fps = spec.get("fps", o.fps)
        require(
            type(fps) is int and fps > 0 and type(spec.get("display", False)) is bool,
            "Invalid fps/display",
        )
        if affected is not None:
            if not affected:
                continue
            applies = path.relative_to(root).as_posix() in affected or any(
                Path(p).match(glob.removeprefix("res://")) for p in affected for glob in depends
            )
            if not applies and (depends or o.changed):
                continue
        runs.append(
            (
                name,
                ["--fixed-fps", str(fps), "--script", res(root, path), "--", *args, *o.user_args],
                o.display or spec.get("display", False),
            )
        )
    engine = Engine(root, o)
    if not is_test:
        name, args, display = runs[0]
        return {"name": name, **engine.run(args, display=display, result=True)}
    params = read_json(o.matrix) if o.matrix else {}
    require(
        isinstance(params, dict)
        and all(
            re.fullmatch(r"[\w-]+", k)
            and isinstance(v, list)
            and v
            and all(isinstance(x, (str, bool)) or numeric(x) for x in v)
            for k, v in params.items()
        ),
        "Matrix expects arrays of scalars",
    )
    total = len(runs) * o.repeat * math.prod(map(len, params.values()))
    require(total <= 10000 and len(params) <= 64, "At most 10000 runs and 64 dimensions")
    if o.case:
        require(o.case <= total, "Unknown case")
    if o.report:
        output(o.report, False)
    batch = bool(o.matrix or o.repeat > 1 or o.aggregate or o.report or o.case)
    reports = []
    failed = []
    metrics = {}
    case = 0
    for name, args, display in runs:
        for values in itertools.product(*params.values()):
            cli = [
                part
                for k, v in zip(params, values)
                for part in ["--" + k, v if isinstance(v, str) else compact(v)]
            ]
            for repeat in range(o.repeat):
                case += 1
                if o.case and o.case != case:
                    continue
                row = {"name": name}
                if batch:
                    row.update(case=case, params=dict(zip(params, values)), iteration=repeat + 1)
                try:
                    row.update(engine.run(args + cli, display=display, result="optional"))
                    if isinstance(row.get("result"), dict):
                        for key, val in row["result"].items():
                            if numeric(val):
                                metrics.setdefault((name, key), []).append(val)
                except Failure as exc:
                    if not batch or exc.code != 4:
                        exc.info.update(test=name, passed=len(reports))
                        raise
                    failed.append(case)
                    row.update(error=str(exc), **exc.info)
                reports.append(row)
    if not batch:
        return {**info, "passed": len(reports), **window(o, reports)}
    info.update(
        runs=len(reports),
        passed=len(reports) - len(failed),
        failed=len(failed),
        failed_cases=failed[: o.limit],
    )
    if metrics:
        info["metrics"] = {}
        for (name, key), values in metrics.items():
            info["metrics"].setdefault(name, {})[key] = stats(values)
    if o.report:
        with open(o.report, "x", encoding="utf8") as f:
            f.write(compact({**info, "cases": reports}) + "\n")
        info["report"] = o.report
    if not o.aggregate:
        info.update(window(o, reports))
    if failed:
        info["first_failure"] = next(row for row in reports if "error" in row)
        raise Failure("Test cases failed", 4, **info)
    return info
