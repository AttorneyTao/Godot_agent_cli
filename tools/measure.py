"""Compare raw output and JSON for equivalent queries on a temporary project."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    import tiktoken
except ImportError:
    encoding = None
else:
    encoding = tiktoken.get_encoding("o200k_base")

cli = [sys.executable, str(Path(__file__).resolve().parents[1] / "gdai-dev")]


def measure(label, raw, reply):
    row = {"query": label, "bytes": [len(raw), len(reply)]}
    if encoding:
        row["o200k_base"] = [len(encoding.encode(x.decode())) for x in (raw, reply)]
    print(json.dumps(row))


with TemporaryDirectory(prefix="gdai-measure-") as d:
    root = Path(d)

    def run(*args):
        return subprocess.check_output([*cli, "-p", d, *args], cwd=d)

    run("project", "init", d)
    source = root / "items.gd"
    source.write_text(
        "extends Node\n\n"
        + "".join(f"func value_{n}(x):\n\treturn x + {n}\n\n" for n in range(100)),
        encoding="utf-8",
    )
    measure(
        "value_25", source.read_bytes(), run("script", "read", "items.gd", "--symbol", "value_25")
    )

    (root / "checks.gd").write_text(
        'extends SceneTree\nfunc _initialize():\n\tfor i in 100:\n\t\tprint("PASS item ",i)\n\tquit()\n',
        encoding="utf-8",
    )
    result = run("test", "checks.gd", "--log", "checks.log")
    measure("test status", (root / "checks.log").read_bytes(), result)
