"""Keep a full optional local result separate from bounded agent responses."""

import json
from pathlib import Path

from .core import compact, read_json, require


def prepare(o):
    if o.diff:
        o.baseline = read_json(o.diff)
        require(isinstance(o.baseline, dict), "Expected an object as --diff baseline")
    if o.save_result:
        require(not Path(o.save_result).exists(), "Result already exists")


def render(o, data, error=False):
    if not o:
        return compact(data)
    if not error:
        if o.save_result:
            with open(o.save_result, "x", encoding="utf8") as f:
                f.write(compact(data) + "\n")
        if o.diff:
            removed = sorted(o.baseline.keys() - data.keys())
            data = {
                "ok": True,
                **{k: v for k, v in data.items() if k not in o.baseline or o.baseline[k] != v},
            }
            if removed:
                data["removed"] = removed
        if o.fields:
            names = o.fields.split(",")
            data = {k: v for k, v in data.items() if k == "ok" or k in names}

    def encode(d):
        return (
            json.dumps(d, ensure_ascii=False, indent=2, allow_nan=False)
            if o.pretty and not o.max_bytes
            else compact(d)
        )

    def fits(s):
        return not o.max_bytes or len(s.encode()) + 1 <= o.max_bytes

    text = encode(data)
    if fits(text):
        return text
    out = {"ok": data["ok"], "truncated": True}
    if error:
        out["code"] = data["code"]
    for k in ["error", "total", "passed", "failed", "next", "output", "file", *data]:
        if k not in data or k in out:
            continue
        v = data[k]
        if fits(encode({**out, k: v})):
            out[k] = v
        elif isinstance(v, list):
            if k == "items":
                out.pop("next", None)
            for i in range(1, len(v) + 1):
                candidate = {**out, k: v[:i]}
                if k == "items":
                    candidate["next"] = o.offset + i
                if not fits(encode(candidate)):
                    break
                out = candidate
    return encode(out)
