"""Regression checks use the real engine and public JSON contract."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

import test_cli

VISUAL = bool(os.getenv("GDAI_VISUAL"))


class Features(unittest.TestCase):
    setUp = test_cli.Project.setUp
    sample = test_cli.Project.sample
    write = test_cli.Project.write
    invoke = test_cli.Project.invoke

    def actor(self):
        self.sample("world")
        self.write(
            "actor.gd",
            """extends Node2D
var ticks=0
var data={"items":[{"ready":false}]}
var events_seen=0
func _process(_dt):
	ticks+=1
	position.x+=1
func _input(e):
	if e is InputEventKey and e.pressed and e.ctrl_pressed and e.keycode==KEY_1:data.items[0].ready=true
	if e is InputEventMouseMotion or e is InputEventMouseButton or e is InputEventJoypadButton or e is InputEventJoypadMotion:
		events_seen+=1
""",
        )
        self.invoke("node", "set", "world.tscn", ".", '{"script":{"$res":"actor.gd"}}')

    def test_batch_input_and_time(self):
        self.actor()
        v = self.invoke(
            "probe",
            "--at-frames",
            "1,4,8",
            "--props",
            "ticks,position.x",
            "data.items[0].ready",
            "--inputs",
            '[{"frame":1,"key":"Ctrl+1"}]',
        )
        self.assertEqual(v["items"], [[1, 1, 1, False], [4, 4, 4, True], [8, 8, 8, True]])
        events = [
            {"frame": 0, "wheel": 2},
            {"frame": 1, "drag": [[2, 2], [38, 40]], "duration": 3},
            {"frame": 2, "button": "right", "position": [32, 32]},
            {"frame": 3, "joy_axis": 0, "value": 0.2},
            {"frame": 4, "joy_button": 1},
        ]
        v = self.invoke(
            "probe", "--at-frames", 6, "--props", "events_seen", "--inputs", json.dumps(events)
        )
        self.assertGreaterEqual(v["items"][0][1], 14)
        self.invoke("probe", "--frames", 2, "--inputs", json.dumps(events), code=2)
        self.invoke("probe", "--at-frames", "3,2", "--props", "ticks", code=2)

    def test_scenario(self):
        self.actor()
        spec = {
            "steps": [
                {"wait_frames": 2},
                {"repeat": 2, "steps": [{"key": "Ctrl+1"}, {"wait_frames": 1}]},
                {"wait_until": {"property": "ticks", "gte": 6, "timeout": 5}},
                {"assert": {"property": "data.items.0.ready", "equals": True}},
                {"assert_delta": {"property": "position", "equals": [2, 0], "frames": 2}},
                {"sample": {"props": ["ticks"], "frames": 4, "every": 2}},
                {"read": {"props": ["ticks"]}},
            ]
        }
        v = self.invoke("scenario", "run", json.dumps(spec))
        self.assertEqual(v["assertions"], 3)
        self.assertEqual(v["items"][:2], [[10, 10], [12, 12]])
        bad = {
            "steps": [
                {"assert": {"property": "ticks", "equals": 42}},
                {"wait_until": {"property": "ticks", "gt": 9, "timeout": 2}},
            ],
            "stop_on_failure": False,
        }
        v = self.invoke("scenario", "run", json.dumps(bad), code=4)
        self.assertEqual(v["failures"], 2)
        self.assertEqual(v["errors"][1]["actual"], 2)
        self.invoke("scenario", "run", '{"steps":[{"screenshot":"../outside.png"}]}', code=2)
        self.invoke("scenario", "run", '{"steps":[{"run":"bad"}]}', code=2)

    def test_controls(self):
        self.invoke(
            "scene",
            "create",
            "world.tscn",
            "--type",
            "Control",
            "--ops",
            '[{"op":"add","name":"Switch","type":"Button","props":{"size":[180,80],"toggle_mode":true}}]',
        )
        v = self.invoke(
            "probe",
            "--at-frames",
            "1,3,6",
            "--at",
            "Switch",
            "--props",
            "button_pressed",
            "--inputs",
            '[{"frame":1,"click_node":"Switch"},{"frame":3,"click":[40,35]}]',
        )
        self.assertEqual(v["items"], [[1, False], [3, True], [6, False]])

    def test_trace_and_profile(self):
        self.actor()
        a = self.invoke(
            "trace",
            "--props",
            "ticks,position",
            "--every",
            2,
            "--frames",
            20,
            "--raw",
            "trace.csv",
            "--summary",
        )
        self.assertEqual(a["summary"]["ticks"]["delta"], 18)
        self.assertEqual(len((self.work / "trace.csv").read_text().splitlines()), 11)
        a = self.invoke(
            "trace",
            "--source",
            '{"fields":["frame","x"],"rows":[[1,1],[2,6],[3,1]]}',
            "--summary",
            "--jump",
            4,
            "--raw",
            "trace.jsonl",
        )
        self.assertEqual(a["summary"]["x"]["oscillations"], 1)
        self.assertEqual(a["summary"]["x"]["discontinuities"], 2)
        pr = self.invoke("profile", "--frames", 10, "--warmup", 2, "--output", "profile.json")
        self.assertGreater(pr["metrics"]["frame_ms"]["mean"], 0)
        self.invoke("profile", "compare", "profile.json", "profile.json")
        pr["metrics"]["frame_ms"]["p95"] += 150
        (self.work / "bad.json").write_text(json.dumps(pr))
        r = self.invoke("profile", "compare", "profile.json", "bad.json", code=4)
        self.assertEqual(list(r["regressions"]), ["frame_ms"])

    def test_index_scope(self):
        self.write("base.gd", "extends Node\nfunc add(x):return x+1\n")
        self.write(
            "child.gd",
            'extends "res://base.gd"\nfunc call_add():return add(5)\nfunc other():return call_add()\n',
        )
        self.write("other.gd", "extends Node\n")
        self.invoke("project", "snapshot")
        self.assertEqual(self.invoke("check", "--changed")["checked"], 0)
        self.write("base.gd", "extends Node\nfunc add(x):return x+2\n")
        self.assertEqual(self.invoke("check", "--changed")["checked"], 1)
        self.assertEqual(self.invoke("check", "--affected")["checked"], 2)
        self.assertEqual(
            self.invoke("script", "inheritance", "child.gd")["chain"],
            ["child.gd", "base.gd", "Node"],
        )
        for verb in ["locate", "refs", "callers"]:
            self.assertEqual(self.invoke("script", verb, "add")["total"], 1)
        self.assertEqual(self.invoke("script", "callees", "call_add")["items"][0][-1], "add")
        self.assertEqual(
            self.invoke("script", "context", "child.gd", "--symbol", "other", "--depth", 2)[
                "total"
            ],
            2,
        )
        self.assertEqual(
            self.invoke("script", "read", "child.gd", "--symbols", "call_add,other")["total"], 2
        )
        self.write("other.gd", "extends Node\nfunc read(p):return load(p)\n")
        self.assertIn("fallback", self.invoke("check", "--affected"))
        self.write("other.gd", "extends Node\nfunc r():return 2\n")
        self.write(
            "project.godot",
            (self.root / "project.godot").read_text() + '\n[autoload]\nFoo="*res://base.gd"\n',
        )
        self.assertIn("fallback", self.invoke("check", "--affected"))

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_git_scope(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

        git("init")
        self.write("a.gd", "extends Node\n")
        git("add", ".")
        git(
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "user.name=Fixture",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-m",
            "base",
        )
        self.write("b.gd", "extends Node\n")
        self.assertEqual(self.invoke("check", "--changed", "--since", "HEAD")["checked"], 1)

    def test_jobs(self):
        self.write(
            "job.gd",
            """extends SceneTree
func _initialize():
	var args=OS.get_cmdline_user_args()
	var k=int(args[-1]) if args else 1
	print("GDAI_RESULT ",JSON.stringify({"checks":k}))
	quit(1 if k==9 else 0)
""",
        )
        self.write(
            ".gdai.json",
            json.dumps(
                {
                    "tests": {
                        "one": {"script": "job.gd", "depends": ["a.gd"]},
                        "two": {"script": "job.gd", "depends": ["b.gd"]},
                    },
                    "workflows": {
                        "one": [
                            {"cmd": "check", "changed": True},
                            {"cmd": "test", "affected": True},
                        ],
                        "bad": [{"cmd": "test", "args": ["one", "--", "9"]}],
                    },
                }
            ),
        )
        self.invoke("project", "snapshot")
        self.write("a.gd", "extends Node\n")
        self.assertEqual(self.invoke("test", "--affected")["passed"], 1)
        self.assertEqual(self.invoke("workflow", "one")["steps"], 2)
        self.assertEqual(self.invoke("workflow", "bad", code=4)["workflow_step"], 1)
        r = self.invoke(
            "test",
            "one",
            "--aggregate",
            "--matrix",
            '{"seed":[1,3]}',
            "--repeat",
            2,
            "--report",
            "cases.json",
        )
        self.assertEqual(r["metrics"]["one"]["checks"]["mean"], 2)
        self.assertEqual(len(json.loads((self.work / "cases.json").read_text())["cases"]), 4)
        r = self.invoke("test", "one", "--matrix", '{"seed":[1,9,2]}', "--aggregate", code=4)
        self.assertEqual(r["failed_cases"], [2])
        self.assertEqual(
            self.invoke("test", "one", "--matrix", '{"seed":[1,9,2]}', "--case", 2, code=4)["runs"],
            1,
        )

    def test_projection(self):
        x = self.invoke("project", "info", "--save-result", "before.json", "--fields", "files")
        self.assertEqual(set(x), {"ok", "files"})
        self.assertEqual(self.invoke("project", "info", "--diff", "@before.json"), {"ok": True})
        x = self.invoke("schema", "--max-bytes", 160)
        self.assertTrue(x["truncated"])
        self.assertLessEqual(len(json.dumps(x, separators=(",", ":")).encode()) + 1, 160)

    def test_atlas_and_import(self):
        self.sample()
        self.write(
            "make.gd",
            """extends SceneTree
func _initialize():
	var image=Image.create(48,24,false,Image.FORMAT_RGBA8)
	image.fill_rect(Rect2i(2,3,16,14),Color.BLUE)
	image.fill_rect(Rect2i(28,4,15,13),Color.RED)
	image.save_png("res://art.png")
	quit()
""",
        )
        self.invoke("test", "make.gd")
        self.invoke("import")
        self.assertEqual(
            self.invoke("atlas", "detect", "art.png", "--output", "manifest.json")["count"], 2
        )
        self.invoke("atlas", "validate", "art.png", "--grid", "2x1")
        self.invoke("atlas", "validate", "art.png", "--grid", "4x1", code=4)
        self.invoke(
            "atlas", "preview", "art.png", "--output", "bounds.png", "--anchors", "--bounds"
        )
        self.assertEqual(
            self.invoke("atlas", "inspect", "art.png", "--grid", "2x1")["items"][0]["baseline"], 17
        )
        self.invoke(
            "animation",
            "create",
            "clips.tres",
            "--sheet",
            "art.png",
            "--regions",
            "@manifest.json",
            "--anchor",
            "custom",
        )
        self.assertIn("margin", (self.root / "clips.tres").read_text())
        self.invoke(
            "animation",
            "create",
            "oops.tres",
            "--sheet",
            "art.png",
            "--regions",
            "[[0,0,90,60]]",
            code=4,
        )
        self.invoke("import", "set", "art.png", "--mipmaps", "true")
        row = self.invoke("import", "inspect", "art.png")["items"][0]
        self.assertGreater(row["mipmaps"], 0)
        cfg = self.root / "art.png.import"
        cfg.write_text(cfg.read_text().replace("mipmaps/generate=true", "mipmaps/generate=false"))
        self.invoke("import", "validate", "art.png", code=4)
        self.invoke("import", "reimport", "art.png")
        self.invoke("import", "validate", "art.png")
        diff = self.invoke(
            "compare", self.root / "art.png", "bounds.png", "--regions", "--diff-image", "diff.png"
        )
        self.assertTrue(diff["changed_regions"])

    @unittest.skipUnless(VISUAL, "set GDAI_VISUAL=1")
    def test_visual(self):
        self.sample("panel")
        self.invoke("screenshot", "crop.png", "--node", "Panel", "--padding", 0, "--scale", 2)
        sheet = self.invoke("capture", "sheet", "--frames", "0,3,7", "--output", "frames.png")
        self.assertEqual(sheet["selected"], [0, 3, 7])
        r = self.invoke("capture", "keyframes", "--frames", 10, "--output", "key.png")
        self.assertEqual(r["selected"], [0])
        plan = {
            "steps": [
                {"wait_frames": 3},
                {"screenshot": "inside.png"},
                {"assert": {"property": "visible", "equals": False}},
            ],
            "failure_screenshot": True,
        }
        bad = self.invoke("scenario", "run", json.dumps(plan), code=4)
        self.assertTrue(Path(bad["errors"][0]["image"]).exists())
        r = self.invoke(
            "record",
            "off.mp4",
            "--backend",
            "offscreen",
            "--resolution",
            "640x360",
            "--frames",
            36,
            "--segment-frames",
            12,
            "--verify",
            "--preview",
            "preview.png",
            "--retries",
            1,
        )
        self.assertEqual(r["verified"]["frames"], 36)
        self.assertEqual(r["segments"], 3)
        self.invoke(
            "capture",
            "sheet",
            "--video",
            "off.mp4",
            "--frames",
            "0,3,12",
            "--output",
            "extract.png",
        )
        self.invoke(
            "capture", "keyframes", "--video", "off.mp4", "--frames", 32, "--output", "extract2.png"
        )
        for name in [
            "frames.png",
            "key.png",
            "preview.png",
            "extract.png",
            "extract2.png",
            "inside.png",
        ]:
            self.assertTrue((self.work / name).is_file())

    def test_spatial_samples(self):
        self.sample("spatial")
        probe = self.invoke(
            "probe", "--at", "Camera", "--at-frames", "1,3", "--props", "position.z"
        )
        self.assertEqual(probe["items"], [[1, 5], [3, 5]])
        plan = {
            "steps": [
                {
                    "assert_delta": {
                        "node": "Camera",
                        "property": "position",
                        "equals": [0, 0, 0],
                        "frames": 3,
                    }
                }
            ]
        }
        self.assertEqual(self.invoke("scenario", "run", json.dumps(plan))["assertions"], 1)

    def test_example_workflow(self):
        self.sample()
        self.invoke(
            "scene",
            "create",
            "panel.tscn",
            "--type",
            "Control",
            "--ops",
            "@" + str(test_cli.EX / "panel.json"),
        )
        for file in ["scenario.json", "smoke.gd"]:
            shutil.copyfile(test_cli.EX / file, self.root / file)
        shutil.copyfile(test_cli.EX / "verify.json", self.root / ".gdai.json")
        self.invoke("project", "snapshot")
        with (self.root / "smoke.gd").open("a") as f:
            f.write("\n")
        self.assertEqual(self.invoke("workflow", "verify")["passed"], 3)

    def test_editorless_import_error(self):
        self.sample()
        self.invoke("import", "set", "world.tscn", "--mipmaps", "true", code=2)
        self.invoke("scenario", "run", '{"steps":[{"click_node":"Rig"}]}', code=4)
        self.invoke(
            "scenario",
            "run",
            '{"steps":[{"wait_until":{"property":"missing","equals":null,"timeout":2}}]}',
            code=4,
        )
