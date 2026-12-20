"""Optional, local-only editor IPC. No server or remote code execution command."""

import json
import shutil
import time
import uuid

from .assets import object_arg
from .core import PACKAGE, Failure, compact, local, require, res


def install(root):
    dest = local(root, "addons/gdai")
    sources = [
        PACKAGE / "addon" / "plugin.cfg",
        PACKAGE / "addon" / "plugin.gd",
        PACKAGE / "engine" / "values.gd",
    ]
    for source in sources:
        target = dest / source.name
        require(
            not target.is_symlink()
            and (not target.exists() or target.read_bytes() == source.read_bytes()),
            "Conflicting addon file",
            path=str(target),
        )
    dest.mkdir(parents=True, exist_ok=True)
    for source in sources:
        if not (dest / source.name).exists():
            shutil.copyfile(source, dest / source.name)
    return {"installed": "res://addons/gdai", "next": "Enable GDAI in Project Settings > Plugins"}


def execute(root, o):
    action = o.cmd.split()[1]
    if action == "install":
        return install(root)
    inbox = local(root, ".godot/gdai")
    session = inbox / "session"
    if not session.is_file():
        raise Failure("Open the editor and enable GDAI in Project Settings > Plugins.", 3)
    payload = {
        "session": session.read_text(encoding="utf-8"),
        "action": action,
        "offset": o.offset,
        "limit": o.limit,
        "expires": time.time() + o.timeout,
    }
    if action == "open":
        file = local(root, o.file)
        require(file.is_file() and file.suffix in (".tscn", ".scn"), "Expected a scene path")
        payload["file"] = res(root, o.file)
    if action in ("select", "set"):
        payload["path"] = o.path
    if action == "set":
        payload["props"] = object_arg(o.props)
        require(payload["props"], "Expected at least one property")
    request = inbox / (uuid.uuid4().hex + ".req")
    response = request.with_suffix(".req.answer")
    staged = request.with_suffix(".part")
    try:
        staged.write_text(compact(payload), encoding="utf-8")
        staged.replace(request)
        deadline = time.monotonic() + o.timeout
        while time.monotonic() < deadline:
            if response.exists():
                out = json.loads(response.read_text(encoding="utf-8"))
                if "error" in out:
                    raise Failure(out["error"], 4)
                return out
            time.sleep(0.05)
        raise Failure("No reply. Check editor state before retrying.", 4)
    finally:
        for path in (staged, request, response):
            path.unlink(missing_ok=True)
