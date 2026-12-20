"""Real-engine benchmarks on a generated, domain-neutral project. Print JSONL."""

import argparse
import json
import shlex
import statistics
import struct
import subprocess
import tempfile
import time
from pathlib import Path

import tiktoken

HERE = Path(__file__).resolve().parents[1]
ENC = tiktoken.get_encoding("o200k_base")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--baseline", type=Path, default=HERE / "gdai-dev", help="legacy gdai-dev path")
parser.add_argument("--cli", type=Path, default=HERE / "gdai-dev")
parser.add_argument("--visual", action="store_true")
parser.add_argument("--runs", type=int, default=1)
opts = parser.parse_args()
cli = opts.cli.resolve()
base = opts.baseline.resolve()


def tokens(text):
    return len(ENC.encode(text, disallowed_special=()))


def dump(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def run(args, old=False, expected=0):
    cmd = list(map(str, args))
    t = time.perf_counter()
    p = subprocess.run(
        [base if old else cli, *cmd],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    elapsed = time.perf_counter() - t
    data = json.loads(p.stdout)
    assert p.returncode == expected and data["ok"] == (expected == 0), data
    return {
        "command": shlex.join(["gdai", *cmd]) + "\n",
        "text": p.stdout,
        "seconds": elapsed,
        "data": data,
    }


def side(entries, extra="", text=None):
    return {
        "input": tokens(extra + "".join(e["command"] for e in entries)),
        "output": tokens("".join(e["text"] for e in entries) if text is None else text),
        "calls": len(entries),
        "ms": round(sum(e["seconds"] for e in entries) * 1000, 1),
    }


def report(label, a, b, **meta):
    results.setdefault(label, []).append({"name": label, "before": a, "after": b, **meta})


def pixels(path):
    w, h = struct.unpack(">II", path.read_bytes()[16:24])
    return w * h


ACTOR = """extends ColorRect
var ticks=0
var active=false
func _input(e):
	if e is InputEventKey and e.pressed and e.keycode==KEY_ENTER:active=true
func _process(_dt):
	ticks+=1
	color=Color.RED if ticks>=5 else Color.BLUE
"""
INPUT = """extends SceneTree
func _initialize():call_deferred("go")
func go():
	change_scene_to_file("res://main.tscn")
	await scene_changed
	await process_frame
	for down in [true,false]:
		var ev=InputEventKey.new()
		ev.keycode=KEY_ENTER
		ev.pressed=down
		Input.parse_input_event(ev)
		Input.flush_buffered_events()
		await process_frame
	print("GDAI_RESULT ",JSON.stringify(current_scene.active))
	quit()
"""


def make():
    run(["project", "init", ".", "--main", "main.tscn"])
    (root / "actor.gd").write_text(ACTOR)
    (root / "main.tscn").write_text("""[gd_scene load_steps=2 format=3]
[ext_resource type="Script" path="res://actor.gd" id="1"]
[node name="Main" type="ColorRect"]
offset_right = 640.0
offset_bottom = 360.0
script = ExtResource("1")
""")
    with (root / "project.godot").open("a") as f:
        f.write("\n[display]\nwindow/size/viewport_width=640\nwindow/size/viewport_height=360\n")
    (root / "manual.gd").write_text(INPUT)
    (root / "unit.gd").write_text("""extends SceneTree
func _initialize():
	var a=OS.get_cmdline_user_args()
	var n=int(a[-1]) if a else 1
	for i in 32:print("PASS ",i)
	print("GDAI_RESULT ",JSON.stringify({"score":n*n}))
	quit()
""")
    (root / "make.gd").write_text("""extends SceneTree
func _initialize():
	var image=Image.create(128,96,false,Image.FORMAT_RGBA8)
	for i in 12:image.fill_rect(Rect2i(4+i%4*32,4+i/4*32,24,24),Color.RED)
	for i in 4:image.save_png("res://sample%d.png"%i)
	quit()
""")
    for i in range(6):
        (root / f"lib{i}.gd").write_text(
            "extends Node\n" + "".join(f"func fn{i}_{n}(x):\n\treturn x+{n}\n\n" for n in range(30))
        )
    pre = ["check", "actor.gd"]
    test = ["test", "unit.gd"]
    probe = ["probe", "--frames", "8", "--depth", "0", "--props", "ticks"]
    flow = [{"cmd": args[0], "args": args[1:]} for args in [pre, test, probe]]
    (root / ".gdai.json").write_text(dump({"workflows": {"verify": flow}}))
    run(["test", "make.gd"])
    run(["import"])
    run(["project", "snapshot"])
    with (root / "actor.gd").open("a") as f:
        f.write("\n# changed\n")
    return [pre, test, probe], dump(flow)


def measure():
    actions, flow = make()
    frames = [5, 15, 30, 60]
    a = [
        run(["probe", "--depth", "0", "--frames", i, "--props", "ticks", "active"], True)
        for i in frames
    ]
    b = run(["probe", "--at-frames", "5,15,30,60", "--props", "ticks,active"])
    assert b["data"]["items"] == [
        [i, e["data"]["items"][0]["values"]["ticks"], False] for i, e in zip(frames, a)
    ]
    report("batch_probe", side(a), side([b]))
    a = run(["task", "manual.gd"], True)
    b = run(
        [
            "probe",
            "--frames",
            2,
            "--inputs",
            '[{"frame":0,"key":"Enter"}]',
            "--props",
            "active",
            "--depth",
            "0",
        ]
    )
    assert a["data"]["result"] is True and b["data"]["items"][0]["values"]["active"] is True
    report("input", side([a], INPUT), side([b]), cached_before_input=side([a])["input"])
    checks = {
        "steps": [
            {"wait_frames": 5},
            {"assert": {"property": "ticks", "equals": 5}},
            {"wait_frames": 10},
            {"assert": {"property": "ticks", "equals": 15}},
        ]
    }
    a = [run(["probe", "--depth", 0, "--frames", n, "--props", "ticks"], True) for n in [5, 15]]
    b = run(["scenario", "run", dump(checks)])
    assert b["data"]["assertions"] == 2 and [
        v["data"]["items"][0]["values"]["ticks"] for v in a
    ] == [5, 15]
    report("scenario", side(a), side([b]))
    b = run(
        ["trace", "--props", "ticks,active", "--frames", 300, "--raw", "samples.jsonl", "--summary"]
    )
    raw = (root / "samples.jsonl").read_text()
    assert len(raw.splitlines()) == 300 and b["data"]["summary"]["ticks"]["delta"] == 299
    report("trace", side([b], text=raw), side([b]), comparison="same_run_raw")
    a = run(["atlas", "inspect", "sample0.png", "--grid", "4x3"])
    b = run(["atlas", "validate", "sample0.png", "--grid", "4x3"])
    assert a["data"]["count"] == b["data"]["count"] == 12 and not a["data"]["issues"]
    report("atlas", side([a]), side([b]), comparison="inspection_vs_gate")
    a = run(["check"], True)
    b = run(["check", "--affected"])
    assert b["data"]["checked"] == 1 and a["data"]["checked"] == 10
    report("incremental", side([a]), side([b]), coverage=[10, 1])
    names = ["fn0_2", "fn0_8", "fn0_16", "fn0_27"]
    a = [run(["script", "read", "lib0.gd", "--symbol", k], True) for k in names]
    b = run(["script", "read", "lib0.gd", "--symbols", ",".join(names)])
    assert [e["data"]["text"].rstrip() for e in a] == [e[2] for e in b["data"]["items"]]
    report("symbols", side(a), side([b]))
    a = run(["import", "inspect", "."])
    b = run(["import", "validate", "."])
    assert a["data"]["total"] == b["data"]["checked"] == 4
    report("imports", side([a]), side([b]), comparison="inspection_vs_gate")
    nums = list(range(1, 9))
    a = [run(["task", "unit.gd", "--", "--n", n], True) for n in nums]
    b = run(["test", "unit.gd", "--matrix", dump({"n": nums}), "--aggregate"])
    assert b["data"]["metrics"]["unit.gd"]["score"]["mean"] == statistics.mean(
        x["data"]["result"]["score"] for x in a
    )
    report("matrix", side(a), side([b]))
    pr = run(["profile", "--frames", 30, "--warmup", 5, "--output", "base.json"])
    other = run(["profile", "--frames", 30, "--warmup", 5, "--output", "current.json"])
    regressions = {
        k
        for k, v in pr["data"]["metrics"].items()
        if other["data"]["metrics"][k]["p95"] > v["p95"] * 1.10
    }
    b = run(["profile", "compare", "base.json", "current.json"], expected=4 if regressions else 0)
    assert set(b["data"]["regressions"]) == regressions
    report(
        "profile_gate",
        side([], text=(root / "base.json").read_text() + (root / "current.json").read_text()),
        side([b]),
        comparison="saved_reports",
    )
    a = run(["script", "read", "lib0.gd", "--symbol", "fn0_2"], True)
    b = run(["script", "read", "lib0.gd", "--symbol", "fn0_2", "--fields", "text"])
    assert a["data"]["text"] == b["data"]["text"]
    report("projection", side([a]), side([b]))
    a = [run(args, True) for args in actions]
    b = run(["workflow", "verify"])
    assert b["data"]["passed"] == 3
    report("workflow", side(a), side([b]), config_tokens=tokens(flow))
    if opts.visual:
        a = [
            run(["screenshot", f"f{i}.png", "--frames", i + 1], True) for i in [0, 3, 5, 8, 10, 12]
        ]
        b = run(["capture", "sheet", "--frames", "0,3,5,8,10,12", "--output", "sheet.png"])
        report(
            "capture",
            side(a),
            side([b]),
            pixels=[
                sum(pixels(root / f"f{i}.png") for i in [0, 3, 5, 8, 10, 12]),
                pixels(root / "sheet.png"),
            ],
        )
        a = run(["record", "a.mp4", "--frames", 36, "--fps", 60], True)
        b = run(
            [
                "record",
                "b.mp4",
                "--frames",
                36,
                "--fps",
                60,
                "--backend",
                "offscreen",
                "--resolution",
                "640x360",
                "--verify",
                "--segment-frames",
                12,
            ]
        )
        assert b["data"]["verified"]["frames"] == 36
        report("record", side([a]), side([b]), comparison="native_vs_verified_silent")


results = {}
for _ in range(opts.runs):
    with tempfile.TemporaryDirectory(prefix="gdai-bench-") as d:
        root = Path(d)
        measure()
for runs in results.values():
    sample = runs[0]
    for key in ["before", "after"]:
        for metric in ["ms", "input", "output"]:
            sample[key][metric] = statistics.median(r[key][metric] for r in runs)
    print(dump(sample))
