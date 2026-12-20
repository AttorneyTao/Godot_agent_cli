"""Read small pieces of a project without launching an engine."""

import json
import os
import re
from collections import Counter
from pathlib import Path

from .core import commit, digest, local, require, res, window

TEXT = {
    ".tscn",
    ".tres",
    ".gd",
    ".cs",
    ".gdshader",
    ".cfg",
    ".godot",
    ".gdshaderinc",
    ".json",
    ".gdextension",
}
DECL = re.compile(
    r"^(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:static|abstract)\s+)?"
    r"(class_name|class|extends|enum|signal|func|var|const)\s+(\w+|[^\s:]+)"
)


def paths(root):
    for directory, dirs, files in os.walk(root):
        p = Path(directory)
        if ".gdignore" in files or (p != root and "project.godot" in files):
            dirs.clear()
            continue
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            f = p / name
            if (
                not name.startswith(".")
                and not name.endswith((".uid", ".import"))
                and not f.is_symlink()
            ):
                yield f


def info(root):
    files = list(paths(root))
    cfg = (root / "project.godot").read_text(encoding="utf-8-sig")

    def value(k):
        match = re.search(r"^" + re.escape(k) + r"\s*=\s*(.+)$", cfg, re.MULTILINE)
        return match[1].strip().strip('"') if match else None

    return {
        "name": value("config/name"),
        "main": value("run/main_scene"),
        "files": len(files),
        "extensions": dict(Counter(p.suffix for p in files).most_common(16)),
        "hash": digest(root / "project.godot"),
    }


def init(o):
    root = Path(o.directory).expanduser().resolve()
    target = root / "project.godot"
    require(not target.exists(), "Project already exists")
    name = o.name or root.name
    content = (
        "config_version=5\n\n[application]\nconfig/name="
        + json.dumps(name, ensure_ascii=False)
        + "\n"
    )
    if o.main:
        content += "run/main_scene=" + json.dumps(res(root, o.main), ensure_ascii=False) + "\n"
    content += '\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
    return {"root": str(root), **commit(o, target, None, content.encode())}


def query(root, o):
    if o.cmd == "project info":
        return info(root)
    if o.cmd == "project tree":
        return window(o, [res(root, p) for p in paths(root) if p.match(o.glob)])
    if o.cmd == "find":
        matches = []
        for p in paths(root):
            if p.suffix not in TEXT or not p.match(o.glob):
                continue
            for n, line in enumerate(
                p.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1
            ):
                if o.text in line:
                    matches.append([res(root, p), n, line.strip()[:200]])
        return window(o, matches)
    p = local(root, o.file)
    require(p.is_file(), "File not found", file=o.file)
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    summary = {"file": res(root, p), "hash": digest(p), "lines": len(lines)}
    decls = [(i, m[1], m[2]) for i, s in enumerate(lines) if (m := DECL.match(s))]
    if o.cmd == "script outline":
        rows = [[i + 1, k, n] for i, k, n in decls if (not o.kind or o.kind == k)]
        return {**summary, **window(o, rows)}
    first = o.start - 1
    last = len(lines)
    if o.symbol:
        select = [i for i, _, name in decls if name == o.symbol]
        require(len(select) == 1, "Expected one top-level symbol", matches=len(select))
        first = select[0]
        last = next((i for i, _, _ in decls if i > first), len(lines))
    require(0 <= first <= len(lines), "Start outside file")
    bounds = window(o, lines[first:last])
    return {
        **summary,
        "start": first + o.offset + 1,
        "text": "\n".join(bounds.pop("items")),
        **bounds,
    }
