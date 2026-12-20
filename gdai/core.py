"""Boundary between projects, the agent and the Godot executable."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


class Failure(Exception):
    def __init__(self, message, code=2, **info):
        super().__init__(message)
        self.code = code
        self.info = info


def require(condition, message, **info):
    if not condition:
        raise Failure(message, **info)


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def resolve_engine(override):
    explicit = override or os.environ.get("GODOT")
    mac = "Godot.app/Contents/MacOS/Godot"
    for candidate in (
        [explicit]
        if explicit
        else [
            "godot4",
            "godot",
            f"/Applications/{mac}",
            f"~/Applications/{mac}",
            f"~/Downloads/{mac}",
        ]
    ):
        exe = shutil.which(os.path.expanduser(candidate))
        if exe:
            return str(Path(exe).resolve())
    raise Failure("Godot 4 not found. Set GODOT or pass --godot /path/to/executable.", 3)


def find_project(raw):
    base = Path(raw or ".").expanduser().resolve()
    if base.name == "project.godot" and base.is_file():
        base = base.parent
    for p in [base] if raw else [base, *base.parents]:
        if (p / "project.godot").is_file():
            return p
    raise Failure("Missing project.godot. Pass -p DIR or use project init DIR.")


def local(root, value):
    if isinstance(value, Path):
        value = str(value)
    require(isinstance(value, str) and bool(value), "Expected project path")
    path = (root / value.removeprefix("res://")).resolve()
    require(path.is_relative_to(root), "Path escapes project", path=value)
    return path


def res(root, value):
    return "res://" + local(root, value).relative_to(root).as_posix()


def invalid_number(value):
    raise ValueError(f"Invalid number: {value}")


def read_json(raw):
    if raw == "-":
        import sys

        raw = sys.stdin.read()
    elif raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8")
    return json.loads(raw, parse_constant=invalid_number)


def window(options, rows, key="items"):
    a = options.offset
    b = a + options.limit
    return {key: rows[a:b], "total": len(rows), **({"next": b} if b < len(rows) else {})}


def commit(options, path, original, content):
    """Stage in the same directory. Never truncate a target on a validation failure."""
    current = digest(path)
    if current != original or (options.if_hash and current != options.if_hash):
        raise Failure("File changed. Read the latest revision and retry.", 5, current=current)
    new_hash = hashlib.sha256(content).hexdigest()
    result = {"changed": original != new_hash, "hash": new_hash}
    if options.dry_run:
        return {**result, "dry_run": True, "hash": original, "preview_hash": new_hash}
    if original == new_hash:
        return result
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".gdai-", delete=False) as f:
        tmp = Path(f.name)
        f.write(content)
    try:
        if original:
            shutil.copymode(path, tmp)
        if digest(path) != original:
            raise Failure("Concurrent edit detected", 5)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return result


# Godot can report script failures with process status zero.
ERROR = re.compile(
    r"^(?:SCRIPT ERROR|ERROR|FATAL|FAIL(?:ED)?|Parse Error|Shader error)\b", re.IGNORECASE
)
WARNING = re.compile(r"^WARNING:", re.IGNORECASE)
COLOR = re.compile(r"\x1b\[[0-9;]*[mK]")


class Engine:
    def __init__(self, root, options):
        self.root = root
        self.opts = options
        self.exe = resolve_engine(options.godot)
        self.log = Path(options.log).expanduser().resolve() if options.log else None

    def run(self, args, *, display=False, command=None, extra_env=None, result=False):
        cmd = command or [
            self.exe,
            "--path",
            str(self.root),
            "--no-header",
            *([] if display else ["--headless"]),
            *args,
        ]
        try:
            with tempfile.TemporaryFile() as output:
                process = subprocess.Popen(
                    cmd,
                    cwd=self.root,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    env={**os.environ, **(extra_env or {})},
                )
                timed_out = False
                try:
                    status = process.wait(timeout=self.opts.timeout)
                except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                    process.kill()
                    process.wait()
                    if isinstance(exc, KeyboardInterrupt):
                        raise
                    timed_out = True
                output.seek(0)
                if self.log:
                    self.log.parent.mkdir(parents=True, exist_ok=True)
                    with self.log.open("ab") as f:
                        shutil.copyfileobj(output, f)
                    output.seek(0)
                if timed_out:
                    raise Failure("Process timed out", 4, seconds=self.opts.timeout)
                errors, warnings, lines, passes = [], 0, 0, 0
                last = []
                answer = None
                for raw in output:
                    line = COLOR.sub("", raw.decode("utf-8", "replace")).strip()
                    if not line:
                        continue
                    lines += 1
                    last = (last + [line[:360]])[-4:]
                    if len(errors) < 8 and (
                        ERROR.match(line) or (errors and line.startswith(("at:", "[0]")))
                    ):
                        errors.append(line[:360])
                    if result and line.startswith("GDAI_RESULT "):
                        answer = line[12:]
                    if WARNING.match(line):
                        warnings += 1
                    if line.startswith("PASS"):
                        passes += 1
        except OSError as exc:
            raise Failure(str(exc), 3) from exc
        summary = {"exit": status, "lines": lines}
        if passes:
            summary["passes"] = passes
        if warnings:
            summary["warnings"] = warnings
        if status or errors:
            raise Failure("Process failed", 4, **summary, diagnostics=errors or last)
        if result is True or (result and answer is not None):
            if not answer or len(answer) > 8192:
                raise Failure(
                    "Task must print GDAI_RESULT followed by JSON (max 8192 characters)", 4
                )
            try:
                summary["result"] = json.loads(answer, parse_constant=invalid_number)
            except ValueError as exc:
                raise Failure("Invalid GDAI_RESULT JSON", 4) from exc
        return summary

    def bridge(self, payload, *, display=False):
        """Keep request, result and serialized snapshots out of res://."""
        with tempfile.TemporaryDirectory(prefix="gdai-") as directory:
            d = Path(directory)
            job = d / "job.json"
            reply = d / "result.json"
            data = d / (
                "result.tscn" if payload.get("file", "").endswith(".tscn") else "result.tres"
            )
            job.write_text(
                compact(
                    {
                        **payload,
                        "reply": str(reply),
                        "output": str(data),
                        "offset": self.opts.offset,
                        "limit": self.opts.limit,
                    }
                ),
                encoding="utf-8",
            )
            script = PACKAGE / "engine" / "bridge.gd"
            self.run(
                ["--quit-after", "3", "--script", str(script), "--", str(job)], display=display
            )
            if not reply.exists():
                raise Failure("No response from Godot. Try --log PATH.", 4)
            info = json.loads(reply.read_text(encoding="utf-8"))
            if not isinstance(info, dict):
                raise Failure("Invalid response from Godot. Try --log PATH.", 4)
            if "error" in info:
                raise Failure(info.pop("error"), 4, **info)
            return info, data.read_bytes() if data.exists() else None
