"""One command registry for argparse and on-demand agent discovery."""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__, assets, catalog, runtime
from .core import Failure, find_project, require, resolve_engine


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Failure(message)


def integer(v):
    x = int(v)
    if x <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return x


def parse(argv):
    g = Parser(add_help=False, allow_abbrev=False)
    g.add_argument("-p", "--project", help="project directory, otherwise nearest ancestor")
    g.add_argument("--godot", help="Godot 4 executable (also GODOT)")
    g.add_argument("--timeout", type=integer, default=90, help="seconds per process")
    g.add_argument("--log", help="append full child output to this file")
    g.add_argument(
        "--limit", "--max-items", dest="limit", type=integer, default=30, help="rows per page"
    )
    g.add_argument("--offset", type=int, default=0, help="first row, zero based")
    g.add_argument("--fields", help="select comma-separated output fields")
    g.add_argument("--max-bytes", type=integer, help="bound JSON output, minimum 64")
    g.add_argument("--diff", help="report changed keys against a JSON result or @file")
    g.add_argument("--save-result", help="write full JSON before filtering to a new file")
    g.add_argument("--pretty", action="store_true")
    g.add_argument("--dry-run", action="store_true", help="stage a write without committing it")
    g.add_argument("--if-hash", help="only update a matching revision")
    if "--" in argv:
        split = argv.index("--")
        argv, user_args = argv[:split], argv[split + 1 :]
    else:
        user_args = []
    options, rest = g.parse_known_args(argv)
    require(options.offset >= 0, "offset must be nonnegative")
    require(options.max_bytes is None or options.max_bytes >= 64, "Minimum --max-bytes is 64")
    p = Parser(
        prog="gdai",
        description="Godot 4 tools. JSON on stdout. Use gdai schema [GROUP] for the command contract.",
        parents=[g],
        allow_abbrev=False,
    )
    commands = p.add_subparsers(required=True, metavar="COMMAND")
    groups = {}
    index = {}
    writers = set()

    def add(name, help_, args="", write=False):
        pieces = name.split()
        target = commands
        if len(pieces) > 1:
            if pieces[0] not in groups:
                parent = commands.add_parser(pieces[0], help=pieces[0] + " commands")
                groups[pieces[0]] = parent.add_subparsers(required=True)
            target = groups[pieces[0]]
        a = target.add_parser(pieces[-1], help=help_, description=help_, allow_abbrev=False)
        a.set_defaults(cmd=name)
        if write:
            writers.add(name)
        index[name] = a
        for field in args.split():
            flag = field.endswith(("*", "?"))
            a.add_argument(field[:-1] if flag else field, **({"nargs": field[-1]} if flag else {}))
        return a

    def fps(a):
        a.add_argument("--fps", type=integer, default=60)

    def props(a):
        a.add_argument("--props", default="{}", help="JSON object, @file or - for stdin")

    def force(a):
        a.add_argument("--force", action="store_true", help="allow replacing output")

    def display(a):
        a.add_argument("--display", action="store_true", help="use the real renderer")

    add("version", "CLI version")
    add("doctor", "Report Godot and video encoder availability")
    add("schema", "List commands or show signatures for one group", "group?")
    a = add("project init", "Create a minimal Godot project", "directory", True)
    a.add_argument("--name")
    a.add_argument("--main", help="main scene, relative to new project")
    add("project info", "Summarize project and file types")
    add("project tree", "List files matching a glob").add_argument("--glob", default="*")
    add("find", "Literal text matches with file and line", "text").add_argument(
        "--glob", default="*"
    )
    add("script outline", "Top-level GDScript symbols", "file").add_argument(
        "--kind", help="func, signal, var, const, ..."
    )
    a = add("script read", "Read a page of source or a single symbol", "file")
    a.add_argument("--start", type=integer, default=1)
    a.add_argument("--symbol")
    a.add_argument("--symbols", help="comma-separated symbols")
    for verb in ("locate", "refs", "callers", "callees"):
        add("script " + verb, "Static GDScript " + verb + " by name", "symbol").add_argument(
            "--file"
        )
    add("script inheritance", "Follow extends edges", "file")
    a = add("script context", "Show linked definitions and calls", "file")
    a.add_argument("--symbol", required=True)
    a.add_argument("--depth", type=integer, default=1)
    add("project snapshot", "Remember content hashes for incremental checks")
    a = add("api", "Query the installed Godot ClassDB", "type")
    a.add_argument("--member", choices=["properties", "methods", "signals"], default="properties")
    a.add_argument("--own", action="store_true")
    a.add_argument("--search", default="")
    a = add(
        "scene create", "Create a .tscn and optionally apply a JSON operation list", "file", True
    )
    a.add_argument("--type", default="Node")
    a.add_argument("--name")
    a.add_argument("--ops", default="[]")

    def tree_options(a):
        a.add_argument("--at", default=".")
        a.add_argument("--depth", type=int, default=64)
        a.add_argument("--props", nargs="+", default=[])

    tree_options(
        add("scene inspect", "List instantiated nodes, optionally selected properties", "file")
    )
    add(
        "scene apply",
        "One transaction, JSON array of add/instance/set/rename/remove",
        "file ops",
        True,
    )
    add("node get", "Read specific values or list stored properties", "file path props*")
    for verb, spec in [("add", "file type name"), ("instance", "file scene name")]:
        a = add("node " + verb, "Add a node or scene instance", spec, True)
        a.add_argument("--parent", default=".")
        props(a)
    add("node set", "Set properties from JSON", "file path props", True)
    add("node rename", "Rename a node", "file path name", True)
    add("node remove", "Remove a subtree", "file path", True)
    props(add("resource create", "Create a native .tres", "file type", True))
    add("resource get", "Read selected values or list stored properties", "file props*")
    add("resource deps", "Direct dependencies of a Godot resource", "file")
    add("resource set", "Update a .tres from JSON", "file props", True)
    a = add(
        "animation create", "Create SpriteFrames from grid or explicit atlas regions", "file", True
    )
    a.add_argument("--sheet", required=True)
    select = a.add_mutually_exclusive_group(required=True)
    select.add_argument("--grid")
    select.add_argument("--regions", help="JSON rect array or @atlas.json")
    a.add_argument("--anchor", choices=["center", "bottom-center", "custom"])
    a.add_argument("--clips", default="{}")
    for verb in ["inspect", "detect", "validate", "preview"]:
        a = add("atlas " + verb, "Analyze sprite geometry by alpha", "file")
        a.add_argument("--grid")
        a.add_argument("--regions")
        a.add_argument("--alpha", type=float, default=0.5)
        a.add_argument("--output")
        a.add_argument("--anchors", action="store_true")
        a.add_argument("--bounds", action="store_true")
        force(a)
    a = add("import", "Import, inspect, validate or reimport selected resources")
    a.add_argument(
        "operation",
        nargs="?",
        default="all",
        choices=["all", "inspect", "validate", "set", "reimport"],
    )
    a.add_argument("files", nargs="*")
    a.add_argument("--mipmaps", choices=["true", "false"])

    def changed(a):
        flags = a.add_mutually_exclusive_group()
        flags.add_argument("--changed", action="store_true")
        flags.add_argument("--affected", action="store_true")
        a.add_argument("--since", help="Git revision or snapshot (default auto)")

    a = add("check", "Parse GDScripts", "files*")
    changed(a)
    a = add("test", "Run tests or a parameter matrix", "name?")
    changed(a)
    a.add_argument("--matrix", help="JSON grid of argument values")
    a.add_argument("--repeat", type=integer, default=1)
    a.add_argument("--aggregate", action="store_true")
    a.add_argument("--report")
    a.add_argument("--case", type=integer, help="replay one 1-based case")
    display(a)
    fps(a)
    a = add("task", "Run one project-defined query and return GDAI_RESULT JSON", "name")
    display(a)
    fps(a)
    a = add("run", "Run a scene for a bounded number of frames")
    display(a)
    fps(a)
    a.add_argument("--scene")
    a.add_argument("--frames", type=integer, default=120)
    add("input list", "List project InputMap actions").add_argument("--search", default="")
    add("workflow", "Run a named .gdai.json workflow", "name")
    a = add("scenario run", "One scene, ordered input, waits, assertions and samples", "spec")
    a.add_argument("--out-dir")
    display(a)
    force(a)
    fps(a)

    def playback(a):
        a.add_argument("--scene")
        a.add_argument("--inputs", default="[]")
        a.add_argument("--resolution")
        fps(a)

    def sampling(a):
        a.add_argument("--node", "--at", default=".")
        a.add_argument("--props", nargs="+", default=[])
        a.add_argument("--every", type=integer, default=1)
        a.add_argument("--raw", help="save samples as CSV or JSONL")
        a.add_argument("--rapid", type=integer, default=5)
        a.add_argument("--jump", type=float)
        a.add_argument("--summary", action="store_true")

    a = add("trace", "Measure changes in live properties")
    a.add_argument("--source", help="reduce a task result with fields and rows")
    playback(a)
    sampling(a)
    display(a)
    a.add_argument("--frames", type=integer, default=120)
    a = add("profile", "Measure real frame costs or compare saved profiles")
    playback(a)
    display(a)
    a.add_argument("--warmup", type=int, default=30)
    a.add_argument("--frames", type=integer, default=180)
    a.add_argument("--output")
    a.add_argument("--threshold", type=float, default=0.1)
    a.add_argument("compare", nargs="?", choices=["compare"])
    a.add_argument("reports", nargs="*")
    for verb in ["sheet", "keyframes"]:
        a = add("capture " + verb, "Extract a PNG contact sheet from a scene or video")
        playback(a)
        force(a)
        a.add_argument("--video")
        a.add_argument("--frames", required=True)
        a.add_argument("--columns", type=integer, default=3)
        a.add_argument("--width", type=integer, default=960)
        a.add_argument("--max-images", type=integer, default=8)
        a.add_argument("--threshold", type=float, default=0.08)
        a.add_argument("--output", default=verb + ".png")
    a = add("probe", "Sample the running scene after a frame sequence")
    tree_options(a)
    a.add_argument("--at-frames", help="comma-separated completed frame counts")
    a.add_argument("--resolution")
    display(a)
    fps(a)
    a.add_argument("--scene")
    a.add_argument("--frames", type=integer, default=30)
    a.add_argument("--inputs", default="[]", help="JSON list of frame/action/pressed events")
    for name, desc in [
        ("screenshot", "Save a rendered PNG"),
        ("record", "Record a movie to AVI or MP4"),
    ]:
        a = add(name, desc, "output")
        a.add_argument("--scene")
        a.add_argument("--frames", type=integer, default=30 if name == "screenshot" else 300)
        a.add_argument("--inputs", default="[]", help="JSON list of frame/action/pressed events")
        a.add_argument("--resolution")
        if name == "screenshot":
            a.add_argument("--node")
            a.add_argument("--rect")
            a.add_argument("--padding", type=int, default=0)
            a.add_argument("--scale", type=float, default=1)
        else:
            a.add_argument("--backend", choices=["movie", "offscreen"], default="movie")
            a.add_argument("--verify", action="store_true")
            a.add_argument("--preview")
            a.add_argument("--segment-frames", type=integer)
            a.add_argument("--retries", type=int, default=0)
        fps(a)
        force(a)
    a = add("compare", "Measure changed pixels", "a b")
    a.add_argument("--tolerance", type=float, default=0)
    a.add_argument("--diff-image")
    a.add_argument("--regions", action="store_true")
    force(a)
    a.add_argument("--max-ratio", type=float)
    a = add("export", "Export pack or application with configured preset", "preset output")
    a.add_argument("--mode", choices=["pack", "release", "debug"], default="pack")
    force(a)
    add("editor install", "Install optional editor bridge, then enable in Project Settings")
    for verb in ["status", "tree", "selected", "save", "play", "stop"]:
        add("editor " + verb, "Live editor " + verb)
    add("editor open", "Open a project scene", "file")
    add("editor select", "Select a node in the open scene", "path")
    add("editor set", "Apply an undoable JSON property change", "path props")

    o = p.parse_args(rest, namespace=options)
    if o.cmd in ("scene inspect", "probe"):
        require(o.depth >= 0, "depth must be nonnegative")
    require(
        not user_args
        or o.cmd
        in [
            "test",
            "task",
            "run",
            "record",
            "screenshot",
            "probe",
            "scenario run",
            "trace",
            "profile",
            "capture sheet",
            "capture keyframes",
        ],
        "Unexpected args after --",
    )
    o.user_args = user_args
    require(
        not (o.dry_run or o.if_hash) or o.cmd in writers,
        "This command does not support --dry-run or --if-hash",
    )
    if o.cmd == "schema":
        if not o.group:
            o.schema = {
                "commands": list(index),
                "globals": [
                    flag for a in g._actions for flag in a.option_strings if flag.startswith("--")
                ],
            }
        else:
            subset = {
                k: {
                    "usage": " ".join(v.format_usage().split())[7:],
                    "about": v.description,
                    **({"transaction": True} if k in writers else {}),
                }
                for k, v in index.items()
                if k == o.group or k.startswith(o.group + " ")
            }
            require(subset, "Unknown command group")
            o.schema = {"commands": subset}
            if o.group in (
                "scenario",
                "scenario run",
                "probe",
                "trace",
                "capture",
                "record",
                "screenshot",
            ):
                from .playback import INPUTS

                o.schema["inputs"] = sorted(INPUTS)
                o.schema["frame_base"] = {"events": 0, "completed_samples": 1}
            if o.group in ("scenario", "scenario run"):
                o.schema["steps"] = [
                    "wait_frames",
                    "wait_until",
                    "read",
                    "sample",
                    "assert",
                    "assert_delta",
                    "repeat",
                    "screenshot",
                ]
                o.schema["example"] = {
                    "steps": [
                        {"key": "Enter"},
                        {"wait_frames": 2},
                        {"assert": {"property": "visible", "equals": True}},
                    ]
                }
            if o.group in ("scene", "scene apply"):
                o.schema["ops"] = {
                    k: {"required": sorted(m), "optional": sorted(n)}
                    for k, (m, n) in assets.OPS.items()
                }
    return o


def dispatch(o):
    if o.cmd == "version":
        return {"version": __version__}
    if o.cmd == "schema":
        return o.schema
    if o.cmd == "doctor":
        import shutil

        exe = resolve_engine(o.godot)
        v = subprocess.run(
            [exe, "--version"], check=False, capture_output=True, text=True, timeout=o.timeout
        )
        require(v.returncode == 0 and v.stdout.startswith("4."), "Expected a Godot 4 editor build")
        return {
            "version": __version__,
            "godot": v.stdout.strip(),
            "executable": exe,
            "ffmpeg": shutil.which("ffmpeg"),
        }
    if o.cmd == "project init":
        return catalog.init(o)
    if (
        o.cmd in ("api", "compare")
        or o.cmd.startswith("atlas ")
        or getattr(o, "video", None)
        or getattr(o, "compare", None)
    ) and not o.project:
        # Offline queries can use a scratch project outside a checkout.
        with tempfile.TemporaryDirectory(prefix="gdai-empty-") as project:
            root = Path(project).resolve()
            (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
            return (assets if o.cmd == "api" else runtime).execute(root, o)
    root = find_project(o.project)
    group = o.cmd.split()[0]
    if o.cmd == "workflow":
        from .jobs import workflow

        return workflow(root, o, parse, dispatch)
    if (
        o.cmd == "project snapshot"
        or (group == "script" and o.cmd not in ("script outline", "script read"))
        or getattr(o, "symbols", None)
    ):
        from .index import query

        return query(root, o)
    if group in ("project", "script", "find"):
        return catalog.query(root, o)
    if group in ("api", "scene", "node", "resource", "animation"):
        return assets.execute(root, o)
    if group == "editor":
        from . import editor

        return editor.execute(root, o)
    return runtime.execute(root, o)


def main():
    from .output import prepare, render

    o = None
    try:
        o = parse(sys.argv[1:])
        prepare(o)
        data = {"ok": True, **dispatch(o)}
        print(render(o, data))
    except Failure as exc:
        print(render(o, {"ok": False, "error": str(exc), "code": exc.code, **exc.info}, error=True))
        raise SystemExit(exc.code) from None
    except (ValueError, OSError, subprocess.SubprocessError, OverflowError) as exc:
        print(render(o, {"ok": False, "code": 2, "error": str(exc)[:600]}, error=True))
        raise SystemExit(2) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None
