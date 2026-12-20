"""Native scene/resource operations. Python owns file boundaries and commit policy."""

import re

from .core import Engine, Failure, commit, digest, local, read_json, require, res

OPS = {
    "add": ({"name", "type"}, {"parent", "props"}),
    "instance": ({"name", "scene"}, {"parent", "props"}),
    "set": ({"path", "props"}, set()),
    "remove": ({"path"}, set()),
    "rename": ({"path", "name"}, set()),
}


def object_arg(raw):
    v = read_json(raw)
    require(isinstance(v, dict), "Expected a JSON object")
    return v


def validate_refs(root, value):
    if isinstance(value, dict):
        if "$res" in value:
            require(set(value) == {"$res"}, "Only $res allowed for an external resource")
            value["$res"] = res(root, value["$res"])
        if "$type" in value:
            require(
                set(value) <= {"$type", "props"}
                and isinstance(value["$type"], str)
                and isinstance(value.get("props", {}), dict),
                "Expected $type and optional props",
            )
        for v in value.values():
            validate_refs(root, v)
    if isinstance(value, list):
        for item in value:
            validate_refs(root, item)


def operations(root, items):
    require(isinstance(items, list), "Expected an array of operations")
    for i, v in enumerate(items):
        require(
            isinstance(v, dict) and isinstance(v.get("op"), str) and v["op"] in OPS,
            f"Unknown operation at {i}",
            supported=list(OPS),
        )
        must, may = OPS[v["op"]]
        keys = set(v) - {"op"}
        require(
            must <= keys <= must | may,
            f"Unexpected or missing keys at {i}",
            required=sorted(must),
            optional=sorted(may),
        )
        require(
            all(isinstance(v[k], str) and v[k] for k in keys - {"props"}),
            f"Invalid path/name/type at {i}",
        )
        if "scene" in v:
            v["scene"] = res(root, v["scene"])
        require(isinstance(v.get("props", {}), dict), f"Expected props object at {i}")
    validate_refs(root, items)
    return items


def animation(root, o):
    clips = object_arg(o.clips)
    spec = {}
    if o.regions:
        from .images import regions

        spec.update(regions=regions(o.regions, o.anchor == "custom"), anchor=o.anchor or "")
        n = len(spec["regions"])
    else:
        require(o.anchor != "custom", "Custom anchors require regions")
        size = dimensions(o.grid)
        n = size[0] * size[1]
        spec["grid"] = size
    require(n <= 65536, "Too many sprite cells")
    if not clips:
        clips = {"default": {"frames": list(range(n))}}
    for k, v in clips.items():
        require(
            k
            and not re.search(r"[,/:]", k)
            and isinstance(v, dict)
            and set(v) <= {"frames", "fps", "loop"},
            "Expected clip name, frames and optional fps, loop",
        )
        frames = v.get("frames")
        require(
            isinstance(frames, list)
            and frames
            and all(type(f) is int and 0 <= f < n for f in frames),
            f"Invalid frame in {k}",
        )
        require(
            type(v.get("fps", 12)) in (int, float)
            and v.get("fps", 12) > 0
            and type(v.get("loop", True)) is bool,
            f"Invalid fps or loop in {k}",
        )
    return {"action": "frames", "sheet": res(root, o.sheet), **spec, "clips": clips}


def dimensions(value):
    require(re.fullmatch(r"[1-9]\d*x[1-9]\d*", value), "Expected positive WIDTHxHEIGHT")
    return list(map(int, value.split("x")))


def payload(root, o):
    if o.cmd == "api":
        return {
            "action": "api",
            "kind": o.type,
            "member": o.member,
            "own": o.own,
            "search": o.search,
        }
    file = res(root, o.file)
    if o.cmd == "scene inspect":
        return {"action": "inspect", "file": file, "at": o.at, "depth": o.depth, "props": o.props}
    if o.cmd == "node get":
        return {"action": "get", "file": file, "at": o.path, "props": o.props}
    if o.cmd == "resource deps":
        return {"file": file, "action": "deps"}
    if o.cmd == "resource get":
        return {"file": file, "action": "resource_get", "props": o.props}
    if o.cmd == "animation create":
        return dict(file=file, **animation(root, o))
    if o.cmd.startswith("resource "):
        props = object_arg(o.props)
        validate_refs(root, props)
        return {
            "action": "resource_new" if o.cmd == "resource create" else "resource_set",
            "file": file,
            "kind": getattr(o, "type", ""),
            "props": props,
        }
    if o.cmd == "scene create":
        return {
            "action": "scene_new",
            "file": file,
            "kind": o.type,
            "name": o.name or local(root, file).stem,
            "ops": operations(root, read_json(o.ops)),
        }
    if o.cmd == "scene apply":
        items = read_json(o.ops)
        require(items, "Empty change set")
    else:
        action = o.cmd.split()[1]
        required, optional = OPS[action]
        args = {k: getattr(o, k) for k in required | optional}
        if "props" in args:
            args["props"] = object_arg(args["props"])
        items = [{"op": action, **args}]
    return {"action": "apply", "file": file, "ops": operations(root, items)}


def preserve_uid(old, new):
    """Use the destination's identity even when ResourceSaver stages elsewhere."""
    header, _, tail = new.partition(b"\n")
    uid = re.compile(rb' uid="uid://[^"]+"')
    header = uid.sub(b"", header)
    if old:
        match = uid.search(old.split(b"\n", 1)[0])
        if match:
            header = header.replace(b"]", match[0] + b"]", 1)
    return header + b"\n" + tail


def execute(root, o):
    job = payload(root, o)
    action = job["action"]
    engine = Engine(root, o)
    if action == "api":
        return engine.bridge(job)[0]
    p = local(root, job["file"])
    original = digest(p)
    creating = action in ("scene_new", "resource_new", "frames")
    if creating:
        require(original is None, "File already exists", file=job["file"])
    else:
        require(original is not None, "File not found", file=job["file"])
    if o.if_hash and o.if_hash != original:
        raise Failure("Revision mismatch", 5, current=original)
    writing = creating or action in ("apply", "resource_set")
    if writing:
        suffix = ".tscn" if action in ("scene_new", "apply") else ".tres"
        require(p.suffix == suffix, "Expected " + suffix)
    result, data = engine.bridge(job)
    result.update(file=job["file"], hash=original)
    if writing:
        if not data:
            raise Failure("Godot returned no staged resource", 4)
        content = preserve_uid(p.read_bytes() if original else b"", data)
        result.update(commit(o, p, original, content))
    return result
