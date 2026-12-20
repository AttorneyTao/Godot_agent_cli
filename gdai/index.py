"""Static name matches and conservative reverse dependencies."""

import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from . import catalog
from .core import commit, compact, digest, local, require, res, window

QUOTED = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|#.*""")
CALL = re.compile(r"\b([^\W\d]\w*)\s*\(")
EXT = re.compile(r"""^\s*extends\s+(?:["']([^"']+)["']|(\w+))""", re.MULTILINE)
RESOURCE = re.compile(r"""(?:\b(?:preload|load)\s*\(\s*|extends\s+|path\s*=\s*)["']([^"']+)["']""")
DYNAMIC = re.compile(
    r"""(?:\b(?:load|preload)\s*\(\s*(?!\s*["'])|\b(?:load|preload)\s*\(\s*["'][^"']*["']\s*[^)\s]|\.call(?:v|_deferred)?\s*\()"""
)


class Index:
    def __init__(self, root):
        self.root = root
        self.files = {
            p.relative_to(root).as_posix(): p.read_text("utf-8-sig", errors="replace")
            for p in catalog.paths(root)
            if p.suffix in catalog.TEXT
        }
        self.defs = defaultdict(list)
        self.names = {}
        self.calls = defaultdict(list)
        self.refs = defaultdict(list)
        self.parents = {}
        self.reverse = defaultdict(set)
        self.dynamic = False
        for file, text in self.files.items():
            if not file.endswith(".gd"):
                continue
            current = None
            for i, line in enumerate(text.splitlines(), 1):
                decl = catalog.DECL.match(line)
                stripped = QUOTED.sub(" ", line)
                if decl:
                    kind, name = decl.groups()
                    if kind == "class_name":
                        self.names[name] = file
                    current = name if kind == "func" else None
                    self.defs[name].append([file, i, kind])
                    stripped = stripped[decl.end() :]
                for token in set(re.findall(r"\b\w+\b", stripped)):
                    self.refs[token].append([file, i])
                for call in CALL.findall(stripped):
                    if call not in ("if", "for", "return", "while", "match", "elif", "func"):
                        self.calls[call].append([file, i, current])
        for file, text in self.files.items():
            if file == "project.godot":
                continue
            if file.endswith(".gd") and DYNAMIC.search(text):
                self.dynamic = True
            match = EXT.search(text)
            if match:
                path, name = match.groups()
                self.parents[file] = (
                    self.resolve(file, path) if path else self.names.get(name, name)
                )
            for path in RESOURCE.findall(text):
                self.reverse[self.resolve(file, path)].add(file)
            for name in set(re.findall(r"\b\w+\b", text)) & self.names.keys():
                self.reverse[self.names[name]].add(file)

    def resolve(self, file, path):
        if path.startswith("res://"):
            return path[6:]
        if path.startswith("uid://"):
            self.dynamic = True
            return path
        p = (self.root / Path(file).parent / path).resolve()
        return p.relative_to(self.root).as_posix() if p.is_relative_to(self.root) else path

    def parents_of(self, file):
        chain = [file]
        while chain[-1] in self.parents:
            nxt = self.parents[chain[-1]]
            if nxt in chain:
                break
            chain.append(nxt)
        return chain


def symbols(root, o):
    require(not o.symbol and o.start == 1, "Choose --symbol, --symbols or --start")
    path = local(root, o.file)
    text = path.read_text("utf-8-sig").splitlines()
    items = [(i, m[2]) for i, line in enumerate(text) if (m := catalog.DECL.match(line))]
    names = o.symbols.split(",")
    data = []
    for name in names:
        matches = [(i, n) for i, (n, k) in enumerate(items) if k == name]
        require(len(matches) == 1, "Expected one top-level symbol", symbol=name)
        i, n = matches[0]
        last = items[i + 1][0] if i + 1 < len(items) else len(text)
        data.append([name, n + 1, "\n".join(text[n:last]).rstrip()])
    return {"file": res(root, o.file), "hash": digest(path), **window(o, data)}


def query(root, o):
    if o.cmd == "project snapshot":
        path = snapshot_path(root)
        data = hashes(root)
        commit(o, path, digest(path), compact(data).encode())
        return {"files": len(data)}
    if o.cmd == "script read":
        return symbols(root, o)
    idx = Index(root)
    file = res(root, o.file)[6:] if o.file else None
    if file:
        require(file in idx.files, "Unknown source")
    if o.cmd == "script inheritance":
        return {"chain": idx.parents_of(file)}
    name = o.symbol

    def select(rows):
        return [row for row in rows if not file or row[0] == file]

    if o.cmd == "script locate":
        rows = select(idx.defs[name])
    elif o.cmd == "script refs":
        rows = select(idx.refs[name])
    elif o.cmd == "script callers":
        rows = select(idx.calls[name])
    else:
        defs = select(idx.defs[name])
        require(defs, "No matching definition")
        frontier = {(f, name) for f, _, _ in defs}
        edges = defaultdict(list)
        for callee, calls in idx.calls.items():
            for f, i, fn in calls:
                edges[(f, fn)].append((i, callee))
        visited = set()
        rows = []
        for _ in range(min(getattr(o, "depth", 1), 32)):
            more = set()
            for f, fn in sorted(frontier - visited):
                visited.add((f, fn))
                for line, called in sorted(edges[(f, fn)]):
                    if o.cmd == "script callees":
                        rows.append([f, line, called])
                    else:
                        origin = idx.defs.get(called, [])
                        rows.append([f, line, fn, called, origin[:5]])
                        more.update((p, called) for p, _, _ in origin)
            frontier = more
    return {"static": True, **window(o, rows)}


def snapshot_path(root):
    return local(root, ".godot/gdai/snapshot.json")


def hashes(root):
    files = list(catalog.paths(root))
    files.extend(
        Path(str(p) + ".import")
        for p in files.copy()
        if Path(str(p) + ".import").is_file() and not Path(str(p) + ".import").is_symlink()
    )
    if (root / ".gdai.json").is_file():
        files.append(local(root, ".gdai.json"))
    return {p.relative_to(root).as_posix(): digest(p) for p in files}


def changes(root, o):
    path = snapshot_path(root)
    if o.since == "snapshot" or (not o.since and path.exists()):
        require(path.is_file(), "Run project snapshot first")
        old = json.loads(path.read_text("utf8"))
        require(isinstance(old, dict), "Invalid snapshot")
        now = hashes(root)
        return {f for f in old.keys() | now.keys() if old.get(f) != now.get(f)}
    ref = o.since or "HEAD"
    require(not ref.startswith("-"), "Invalid revision")
    changed = set()
    for args in [
        ["diff", "--name-only", "--relative", "--no-renames", "-z", ref, "--", "."],
        ["ls-files", "--others", "--exclude-standard", "-z", "--", "."],
    ]:
        p = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, timeout=o.timeout, check=False
        )
        require(
            not p.returncode,
            "No Git baseline. Run project snapshot before editing.",
            detail=p.stderr.decode(errors="replace")[:160],
        )
        changed.update(x for x in p.stdout.decode().split("\0") if x)
    return changed


def scope(root, o):
    changed = changes(root, o)
    changed.update(x[:-7] for x in list(changed) if x.endswith(".import"))
    if not changed or o.changed:
        return changed, {}
    idx = Index(root)
    cfg = idx.files.get("project.godot", "")
    autoload = re.findall(r'="\*?res://([^"]+)"', cfg.partition("[autoload]")[2].split("\n[")[0])
    if (
        idx.dynamic
        or changed.intersection(["project.godot", ".gdai.json", *autoload])
        or any(not local(root, p).exists() for p in changed)
    ):
        return None, {"fallback": "full: dynamic, global or deleted dependency"}
    pending = list(changed)
    while pending:
        for f in idx.reverse[pending.pop()] - changed:
            pending.append(f)
            changed.add(f)
    return changed, {}
