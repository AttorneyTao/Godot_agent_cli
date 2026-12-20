"""Reusable Godot jobs, checks and visual feedback."""

from pathlib import Path

from . import catalog, playback
from .core import Engine, Failure, local, require, res


def destination(value, force):
    p = Path(value).expanduser().resolve()
    require(
        not p.exists() or (force and p.is_file()),
        "Output exists. Choose a different path or pass --force.",
    )
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def execute(root, o):
    if o.cmd in ("test", "task"):
        from .jobs import jobs

        return jobs(root, o)
    engine = Engine(root, o)
    if o.cmd == "input list":
        return engine.bridge({"action": "actions", "search": o.search})[0]
    if o.cmd == "probe":
        return playback.probe(engine, o)
    if o.cmd == "scenario run":
        return playback.drive(engine, o, playback.scenario(root, o))
    if o.cmd in ("trace", "profile"):
        from . import metrics

        return metrics.execute(engine, o)
    if o.cmd == "import":
        from .images import imports

        return imports(engine, o)
    if o.cmd == "check":
        files = [local(root, p) for p in o.files] or [
            p for p in catalog.paths(root) if p.suffix == ".gd"
        ]
        info = {}
        if o.changed or o.affected:
            from .index import scope

            selected, info = scope(root, o)
            if selected is not None:
                files = [p for p in files if p.relative_to(root).as_posix() in selected]
        else:
            require(not o.since, "Use --since with --changed or --affected")
        for i, p in enumerate(files):
            require(p.is_file() and p.suffix == ".gd", "Expected a .gd file")
            try:
                engine.run(["--check-only", "--script", res(root, str(p))])
            except Failure as e:
                e.info.update(file=res(root, str(p)), checked=i)
                raise
        return {"checked": len(files), **info}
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
        from .media import capture

        return capture(engine, o)
    if o.cmd.startswith("capture "):
        from .media import sheet

        return sheet(engine, o)
    if o.cmd.startswith("atlas "):
        from .images import atlas

        return atlas(engine, o)
    if o.cmd == "compare":
        require(
            0 <= o.tolerance <= 1 and (o.max_ratio is None or 0 <= o.max_ratio <= 1),
            "Ratios must be in [0,1]",
        )
        if o.diff_image:
            from .media import png

            require(
                Path(o.diff_image).resolve() not in [Path(o.a).resolve(), Path(o.b).resolve()],
                "Diff output must differ from inputs",
            )
            png(o.diff_image, o.force)
        info, _ = engine.bridge(
            {
                "action": "diff",
                "regions": o.regions,
                "image": str(Path(o.diff_image).resolve()) if o.diff_image else "",
                "a": str(Path(o.a).resolve()),
                "b": str(Path(o.b).resolve()),
                "tolerance": o.tolerance,
            }
        )
        if o.max_ratio is not None and info["ratio"] > o.max_ratio:
            raise Failure("Visual threshold exceeded", 4, **info)
        return info
    raise Failure("Unknown runtime command")
