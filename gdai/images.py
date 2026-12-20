"""Read image geometry using Godot. Keep file and reimport policy on the CLI side."""

import re
import statistics
import tempfile
from pathlib import Path

from . import catalog
from .assets import dimensions
from .core import Failure, commit, compact, digest, local, read_json, require, res, window
from .playback import output


def regions(raw, custom=False):
    data = read_json(raw)
    if isinstance(data, dict):
        require("next" not in data and not data.get("truncated"), "Use a complete region manifest")
        data = data.get("regions", data.get("items"))
    require(isinstance(data, list) and 0 < len(data) <= 4096, "Expected 1-4096 rectangles")
    result = []
    for item in data:
        obj = item if isinstance(item, dict) else {"rect": item}
        r = obj.get("rect")
        require(
            isinstance(r, list)
            and len(r) == 4
            and all(type(i) is int and 0 <= i <= 65536 for i in r)
            and min(r[2:]) > 0,
            "Invalid x,y,w,h",
        )
        if custom:
            a = obj.get("anchor")
            require(
                isinstance(a, list)
                and len(a) == 2
                and all(type(i) is int and 0 <= i <= 65536 for i in a),
                "Expected absolute integer anchor",
            )
        result.append(obj)
    return result


def issues(rows, size, grid):
    typical = (
        [statistics.median(r["bounds"][i] for r in rows if "bounds" in r) for i in (2, 3)]
        if any("bounds" in r for r in rows)
        else [0, 0]
    )
    if not rows:
        yield {"issue": "no_regions"}
    for i, item in enumerate(rows):
        x, y, w, h = item["rect"]
        if item.get("empty"):
            yield {"index": i, "issue": "empty"}
            continue
        if grid:
            l, t, r, b = item["margin"]
            if (
                (x and not l)
                or (y and not t)
                or (x + w < size[0] and not r)
                or (y + h < size[1] and not b)
            ):
                yield {"index": i, "issue": "touches_grid"}
        if any(n < a * 0.5 or n > a * 1.5 for n, a in zip(item["bounds"][2:], typical)):
            yield {"index": i, "issue": "size_outlier"}
        if not grid:
            for j in range(i):
                a, b, c, d = rows[j]["rect"]
                if a < x + w and x < a + c and b < y + h and y < b + d:
                    yield {"index": i, "issue": "overlap", "other": j}
                    break


def atlas(engine, o):
    p = (
        Path(o.file).resolve()
        if not o.project and not o.file.startswith("res://")
        else local(engine.root, o.file)
    )
    require(p.is_file() and 0 <= o.alpha < 1, "Need an existing image and alpha in [0,1)")
    require(not (o.grid and o.regions), "Choose grid or regions")
    preview = o.cmd == "atlas preview"
    target = Path(output(o.output or "atlas-preview.png", o.force)) if o.output or preview else None
    if target:
        require(
            target != p and target.suffix == (".png" if preview else ".json"),
            "Expected fresh PNG preview or JSON manifest",
        )
    job = {
        "action": "atlas",
        "path": str(p),
        "alpha": o.alpha,
        "preview": str(target) if preview else "",
        "bounds": o.bounds or not o.anchors,
        "anchors": o.anchors or not o.bounds,
    }
    if o.grid:
        a, b = dimensions(o.grid)
        require(a * b <= 4096, "Too many cells")
        job["grid"] = [a, b]
    if o.regions:
        job["regions"] = regions(o.regions)
    result = engine.bridge(job)[0]
    rows = result["regions"]
    info = {"size": result["size"], "count": len(rows)}
    problems = list(issues(rows, info["size"], o.grid))
    if target:
        if not preview:
            target.write_text(compact(result) + "\n", encoding="utf8")
        info["output"] = str(target)
    if o.cmd == "atlas validate":
        if problems:
            raise Failure("Atlas issues", 4, **info, **window(o, problems))
    elif not target:
        info.update(window(o, rows))
    return {**info, "issues": len(problems)}


def select_files(root, patterns):
    selected = set()
    for raw in patterns or ["."]:
        path = local(root, raw)
        if path.is_dir():
            selected.update(
                p
                for p in catalog.paths(root)
                if p.is_relative_to(path)
                and (
                    Path(str(p) + ".import").is_file()
                    or p.suffix.lower()
                    in {
                        ".png",
                        ".webp",
                        ".svg",
                        ".jpg",
                        ".wav",
                        ".ogg",
                        ".ttf",
                        ".glb",
                        ".gltf",
                        ".fbx",
                        ".mp3",
                    }
                )
            )
        elif "*" in raw or "?" in raw:
            selected.update(p for p in catalog.paths(root) if p.match(raw.removeprefix("res://")))
        else:
            require(path.is_file(), "Missing source", path=raw)
            selected.add(path)
    require(selected or not patterns, "No matching resources")
    return sorted(selected)


def sidecar(root, p):
    path = Path(str(p) + ".import")
    require(not path.is_symlink() and path.is_file(), "Run gdai import first", path=res(root, p))
    return path


def reimport(engine, files, edits):
    root = engine.root
    # Invalidate both payload and checksum. With only the checksum removed,
    # the editor may reuse its filesystem cache for two edits in the same second.
    cache = root / ".godot" / "imported"
    require(not cache.is_symlink() and cache.resolve().is_relative_to(root), "External Godot cache")
    with tempfile.TemporaryDirectory(prefix="gdai-reimport-") as tmp:
        backups = []
        applied = []
        try:
            for p, (old, content) in edits.items():
                commit(engine.opts, p, digest_bytes(old), content)
                applied.append((p, old, digest_bytes(content)))
            for source in files:
                cfg = sidecar(root, source).read_text(encoding="utf8")
                for name in re.findall(
                    r'^path(?:\.\w+)?="res://\.godot/imported/([^/]+)"', cfg, re.MULTILINE
                ):
                    # Only move generated files with Godot's source-specific cache key.
                    if not re.fullmatch(
                        re.escape(source.name) + r"-[0-9a-f]{32}(?:\.[a-zA-Z0-9_]+)+", name
                    ):
                        continue
                    payload = cache / name
                    checksum = cache / (name[: len(source.name) + 33] + ".md5")
                    for path in (payload, checksum):
                        if path.is_file() and not path.is_symlink():
                            backup = Path(tmp) / str(len(backups))
                            backup.write_bytes(path.read_bytes())
                            backups.append((path, backup))
                            path.unlink()
            engine.run(["--import"])
            rows = engine.bridge({"action": "imports", "files": [res(root, p) for p in files]})[0][
                "rows"
            ]
            bad = [x for x in rows if x["issues"]]
            if bad:
                raise Failure(
                    "Reimport verification failed",
                    4,
                    checked=len(files),
                    **window(engine.opts, bad),
                )
            return rows
        except BaseException:
            for path, backup in backups:
                if not path.exists():
                    path.write_bytes(backup.read_bytes())
            for p, old, h in applied:
                if digest(p) == h:
                    commit(engine.opts, p, h, old)
            raise


def digest_bytes(data):
    import hashlib

    return hashlib.sha256(data).hexdigest()


def imports(engine, o):
    require((o.operation == "set") == bool(o.mipmaps), "Use import set with --mipmaps true/false")
    if o.operation == "all":
        return engine.run(["--import"])
    files = select_files(engine.root, o.files)
    if o.operation in ["set", "reimport"]:
        require(o.files, "Name the files or directory to reimport")
        edits = {}
        for p in files:
            cfg = sidecar(engine.root, p)
            if o.operation == "set":
                old = cfg.read_bytes()
                new, n = re.subn(
                    rb"(?m)^mipmaps/generate=(true|false)",
                    b"mipmaps/generate=" + o.mipmaps.encode(),
                    old,
                )
                require(n == 1, "Resource lacks mipmaps option", file=str(p))
                if old != new:
                    edits[cfg] = (old, new)
        rows = reimport(engine, files, edits)
    else:
        rows = engine.bridge({"action": "imports", "files": [res(engine.root, p) for p in files]})[
            0
        ]["rows"]
    bad = [x for x in rows if x["issues"]]
    if o.operation == "inspect":
        return {"issues": len(bad), **window(o, rows)}
    if bad:
        raise Failure("Import issues", 4, checked=len(files), **window(o, bad))
    return {
        "checked": len(files),
        "issues": 0,
        **({"reimported": len(files)} if o.operation in ("set", "reimport") else {}),
    }
