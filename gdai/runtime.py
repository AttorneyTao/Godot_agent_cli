"""Reusable Godot jobs, checks and visual feedback."""

import json
import shutil
import tempfile
from pathlib import Path

from . import catalog
from .core import PACKAGE, Engine, Failure, compact, local, read_json, require, res, window


def destination(value, force):
    p = Path(value).expanduser().resolve()
    require(
        not p.exists() or (force and p.is_file()),
        "Output exists. Choose a different path or pass --force.",
    )
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def inputs(o):
    result = {}
    events = read_json(o.inputs)
    require(isinstance(events, list), "Expected an action list")
    for event in events:
        require(
            isinstance(event, dict)
            and set(event) == {"frame", "action", "pressed"}
            and type(event["frame"]) is int
            and 0 <= event["frame"] < o.frames
            and isinstance(event["action"], str)
            and type(event["pressed"]) is bool,
            "Expected frame (0-based), action and pressed (boolean) within recording",
        )
        result.setdefault(str(event["frame"]), []).append(event)
    return result


def drive(engine, o, d, tmp=None):
    job = d / "job.json"
    done = d / "done"
    request = {
        "scene": res(engine.root, o.scene) if o.scene else "",
        "frames": o.frames,
        "events": inputs(o),
        "done": str(done),
        "image": str(tmp) if o.cmd == "screenshot" else "",
        "render": o.cmd != "probe" or o.display,
    }
    if o.cmd == "probe":
        request.update(
            live=True, at=o.at, depth=o.depth, props=o.props, limit=o.limit, offset=o.offset
        )
    job.write_text(compact(request), encoding="utf-8")
    args = [
        "--fixed-fps",
        str(o.fps),
        "--disable-vsync",
        "--script",
        str(PACKAGE / "engine" / "capture.gd"),
    ]
    args += ["--audio-driver", "Dummy"] if o.cmd != "record" else ["--write-movie", str(tmp)]
    engine.run(
        args + ["--", *o.user_args],
        display=request["render"],
        extra_env={"GDAI_CAPTURE_JOB": str(job)},
    )
    if not done.is_file():
        raise Failure("Scene exited before frame sequence completed", 4)
    answer = json.loads(done.read_text(encoding="utf-8"))
    if "error" in answer:
        raise Failure(answer["error"], 4)
    return answer


def capture(engine, o):
    still = o.cmd == "screenshot"
    out = destination(o.output, o.force)
    require(
        out.suffix in ([".png"] if still else [".avi", ".mp4"]),
        "Use PNG for screenshots or AVI/MP4 for movies",
    )
    mp4 = out.suffix == ".mp4"
    ffmpeg = shutil.which("ffmpeg")
    if mp4 and not ffmpeg:
        raise Failure("FFmpeg required for MP4. Use .avi for native output.", 3)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".gdai-") as d:
        d = Path(d)
        tmp = d / ("frame.png" if still else "movie.avi")
        drive(engine, o, d, tmp)
        if not tmp.exists():
            raise Failure("Scene exited before capture completed", 4)
        if mp4:
            encoded = d / "movie.mp4"
            engine.run(
                [],
                command=[
                    ffmpeg,
                    "-v",
                    "error",
                    "-i",
                    str(tmp),
                    "-ss",
                    str(2 / o.fps),
                    "-t",
                    str(o.frames / o.fps),
                    "-c:v",
                    "libx264",
                    "-crf",
                    "18",
                    "-pix_fmt",
                    "yuv420p",
                    "-vf",
                    "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                    str(encoded),
                ],
            )
            tmp = encoded
        tmp.replace(out)
    return {
        "output": str(out),
        "ticks": o.frames,
        "fps": o.fps,
        "bytes": out.stat().st_size,
        **({"raw_movie": True} if not still and not mp4 else {}),
    }


def jobs(root, o):
    config = root / ".gdai.json"
    registry = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    require(
        isinstance(registry, dict) and isinstance(registry.get(o.cmd + "s", {}), dict),
        "Expected .gdai.json job object",
    )
    tests = registry.get(o.cmd + "s", {})
    if o.name == "list":
        return window(o, sorted(tests))
    if o.name == "all" and o.cmd == "test":
        require(tests, "Define tests in .gdai.json or pass a .gd path")
        selected = list(tests.items())
    elif o.name in tests:
        selected = [(o.name, tests[o.name])]
    else:
        selected = [(o.name, {"script": o.name})]
    runs = []
    for name, spec in selected:
        require(
            isinstance(spec, dict) and set(spec) <= {"script", "args", "display", "fps"},
            "Expected script and optional args, display, fps",
            test=name,
        )
        path = local(root, spec.get("script"))
        require(path.is_file() and path.suffix == ".gd", "Unknown test or script", test=name)
        args = spec.get("args", [])
        require(
            isinstance(args, list) and all(isinstance(s, str) for s in args),
            "Expected list of argument strings",
        )
        fps = spec.get("fps", o.fps)
        require(
            type(fps) is int and fps > 0 and type(spec.get("display", False)) is bool,
            "Invalid fps/display",
        )
        runs.append(
            (
                name,
                [
                    "--fixed-fps",
                    str(fps),
                    "--script",
                    res(root, path.as_posix()),
                    "--",
                    *args,
                    *o.user_args,
                ],
                o.display or spec.get("display", False),
            )
        )
    engine = Engine(root, o)
    summaries = []
    for name, args, display in runs:
        try:
            summaries.append(
                {"name": name, **engine.run(args, display=display, result=o.cmd == "task")}
            )
        except Failure as e:
            e.info.update(test=name, passed=len(summaries))
            raise
    if o.cmd == "task":
        return summaries[0]
    return {"passed": len(runs), **window(o, summaries)}


def execute(root, o):
    if o.cmd in ("test", "task"):
        return jobs(root, o)
    engine = Engine(root, o)
    if o.cmd == "input list":
        return engine.bridge({"action": "actions", "search": o.search})[0]
    if o.cmd == "probe":
        with tempfile.TemporaryDirectory(prefix="gdai-probe-") as directory:
            return drive(engine, o, Path(directory))
    if o.cmd == "import":
        return engine.run(["--import"])
    if o.cmd == "check":
        files = [local(root, p) for p in o.files] or [
            p for p in catalog.paths(root) if p.suffix == ".gd"
        ]
        for i, p in enumerate(files):
            require(p.is_file() and p.suffix == ".gd", "Expected a .gd file")
            try:
                engine.run(["--check-only", "--script", res(root, str(p))])
            except Failure as e:
                e.info.update(file=res(root, str(p)), checked=i)
                raise
        return {"checked": len(files)}
    if o.cmd == "export":
        path = destination(o.output, o.force)
        summary = engine.run(["--export-" + o.mode, o.preset, str(path)])
        if not path.exists():
            raise Failure("Export did not produce output", 4)
        return {**summary, "output": str(path)}
    if o.cmd == "run":
        args = ["--fixed-fps", str(o.fps), "--quit-after", str(o.frames)]
        if o.scene:
            args += ["--scene", res(root, o.scene)]
        return engine.run(args + ["--", *o.user_args], display=o.display)
    if o.cmd in ("screenshot", "record"):
        return capture(engine, o)
    if o.cmd == "compare":
        require(
            0 <= o.tolerance <= 1 and (o.max_ratio is None or 0 <= o.max_ratio <= 1),
            "Ratios must be in [0,1]",
        )
        info, _ = engine.bridge(
            {
                "action": "diff",
                "a": str(Path(o.a).resolve()),
                "b": str(Path(o.b).resolve()),
                "tolerance": o.tolerance,
            }
        )
        if o.max_ratio is not None and info["ratio"] > o.max_ratio:
            raise Failure("Visual threshold exceeded", 4, **info)
        return info
    raise Failure("Unknown runtime command")
