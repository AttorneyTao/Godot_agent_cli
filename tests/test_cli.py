"""Run the installed entrypoint or the checkout against throwaway Godot projects."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"
CLI = (
    [os.environ["GDAI_BIN"]]
    if "GDAI_BIN" in os.environ
    else [sys.executable, str(ROOT / "gdai-dev")]
)


class Project(unittest.TestCase):
    def invoke(self, *args, code=0, stdin="", cwd=None):
        cmd = [*CLI, "--timeout", "15", "-p", str(self.root), *map(str, args)]
        run = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            input=stdin,
            cwd=cwd or self.work,
            timeout=35,
        )
        self.assertEqual(run.returncode, code, (cmd, run.stdout, run.stderr))
        self.assertEqual(len(run.stdout.splitlines()), 1, run.stdout)
        data = json.loads(run.stdout)
        self.assertEqual(data["ok"], code == 0)
        return data

    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="gdai-tests-")
        self.addCleanup(d.cleanup)
        self.work = Path(d.name)
        self.root = self.work / "通用 project"
        self.invoke("project", "init", self.root, "--main", "world.tscn")

    def write(self, path, text):
        (self.root / path).write_text(text, encoding="utf-8")

    def sample(self, kind="world"):
        cls = {"spatial": "Node3D", "panel": "Control", "world": "Node2D"}[kind]
        return self.invoke(
            "scene",
            "create",
            "world.tscn",
            "--type",
            cls,
            "--ops",
            "@" + str(EX / (kind + ".json")),
        )

    def test_help_paths_and_pagination(self):
        self.assertIn("add", self.invoke("schema", "scene")["ops"])
        self.assertEqual(self.invoke("project", "info")["main"], "res://world.tscn")
        self.invoke("project", "init", self.root, code=2)
        self.write(
            "x.gd",
            "extends Node\nsignal received\nfunc compute(n):\n\treturn n+1\nfunc other():\n\tpass\n",
        )
        sub = self.root / "ignored"
        sub.mkdir()
        (sub / ".gdignore").touch()
        (sub / "bad.gd").touch()
        tree = self.invoke("project", "tree", "--limit", 1)
        self.assertEqual((tree["total"], tree["next"]), (2, 1))
        self.assertEqual(self.invoke("project", "tree", "--offset", 1)["items"], ["res://x.gd"])
        self.assertEqual(self.invoke("script", "outline", "x.gd", "--kind", "func")["total"], 2)
        self.assertNotIn(
            "other", self.invoke("script", "read", "x.gd", "--symbol", "compute")["text"]
        )
        self.assertEqual(self.invoke("find", "compute")["items"][0][1], 3)
        self.invoke("script", "read", "../outside", code=2)
        self.invoke("node", "set", "world.tscn", ".", "{bad", code=2)
        self.invoke("run", "--dry-run", code=2)
        self.invoke("script", "outline", "x.gd", "--limit", "0", code=2)

    def test_batch_rollback_and_hash(self):
        v = self.sample()
        file = self.root / "world.tscn"
        snapshot = file.read_bytes()
        start = self.invoke("node", "get", "world.tscn", "Rig/Focus", "position")
        self.assertEqual(start["values"]["position"], [20, 16])
        self.assertEqual(v["hash"], start["hash"])
        self.invoke(
            "scene",
            "apply",
            "world.tscn",
            "-",
            stdin='[{"op":"remove","path":"Rig"},{"op":"remove","path":"Missing"}]',
            code=4,
        )
        self.invoke("node", "add", "world.tscn", "Node", "Rig", code=4)
        self.invoke("node", "set", "world.tscn", "Rig", '{"typo":22}', code=4)
        self.invoke("node", "set", "world.tscn", "Rig", '{"scale":true}', code=4)
        preview = self.invoke("node", "remove", "world.tscn", "Rig", "--dry-run")
        self.assertEqual(preview["hash"], start["hash"])
        self.assertEqual(snapshot, file.read_bytes())
        self.invoke("node", "rename", "world.tscn", "Rig", "Camera", "--if-hash", v["hash"])
        self.invoke("node", "remove", "world.tscn", "Camera", "--if-hash", v["hash"], code=5)
        self.assertEqual(
            self.invoke("scene", "inspect", "world.tscn", "--at", "Camera")["total"], 2
        )
        self.invoke("node", "remove", "world.tscn", "Camera")
        self.assertEqual(self.invoke("scene", "inspect", "world.tscn")["total"], 3)

    def test_native_3d_and_resources(self):
        self.sample("spatial")
        self.assertEqual(
            self.invoke("node", "get", "world.tscn", "Camera", "position")["values"]["position"],
            [0, 0, 5],
        )
        self.invoke(
            "resource",
            "create",
            "surface.tres",
            "StandardMaterial3D",
            "--props",
            '{"albedo_color":"#cc0022"}',
        )
        self.invoke("resource", "set", "surface.tres", '{"metallic":0.5}')
        self.assertEqual(
            self.invoke("resource", "get", "surface.tres", "metallic")["values"]["metallic"], 0.5
        )
        self.invoke(
            "node", "set", "world.tscn", "Box", '{"material_override":{"$res":"surface.tres"}}'
        )
        self.assertIn(
            "res://surface.tres", str(self.invoke("resource", "deps", "world.tscn")["items"])
        )
        self.invoke("node", "set", "world.tscn", "Box", '{"mesh":{"$res":"surface.tres"}}', code=4)
        self.invoke("node", "set", "world.tscn", "Box", '{"mesh":{"$res":"../bad"}}', code=2)
        self.assertTrue(self.invoke("api", "Camera3D", "--search", "fov")["total"])
        self.assertTrue(
            self.invoke("api", "Node", "--member", "methods", "--search", "add_child")["total"]
        )

    def test_control_and_script(self):
        self.sample("panel")
        self.write("view.gd", "extends Control\n@export var volume: float = 1.0\n")
        self.invoke("node", "set", "world.tscn", ".", '{"volume":0.75,"script":{"$res":"view.gd"}}')
        self.assertEqual(
            self.invoke("node", "get", "world.tscn", ".", "volume")["values"]["volume"], 0.75
        )
        self.assertEqual(
            self.invoke("node", "get", "world.tscn", "Panel", "size")["values"]["size"], [260, 80]
        )
        self.invoke("check")
        self.invoke("run", "--frames", 4)
        self.write("broken.gd", "extends Node\nfunc broken(\n")
        result = self.invoke("check", "broken.gd", code=4)
        self.assertIn("broken.gd", str(result))

    def test_instances_and_uid(self):
        self.sample()
        self.invoke("scene", "create", "sub.tscn", "--type", "Node2D")
        self.invoke("node", "add", "sub.tscn", "Label", "Caption")
        self.invoke("node", "instance", "world.tscn", "sub.tscn", "A")
        self.invoke("node", "instance", "sub.tscn", "world.tscn", "Recursive", code=4)
        self.invoke("node", "set", "world.tscn", "A/Caption", '{"text":"Oops"}', code=4)
        file = self.root / "world.tscn"
        self.write(
            "world.tscn",
            file.read_text().replace("format=3]", 'format=3 uid="uid://busbdmeggxt84"]', 1),
        )
        self.invoke("node", "set", "world.tscn", "A", '{"position":[3,4]}')
        self.assertIn('uid="uid://busbdmeggxt84"', file.read_text().splitlines()[0])
        self.assertIn("instance=ExtResource", file.read_text())
        self.assertEqual(self.invoke("scene", "inspect", "world.tscn", "--at", "A")["total"], 2)
        self.write(
            "derived.tscn",
            '[gd_scene format=3]\n[ext_resource type="PackedScene" path="res://sub.tscn" id="1"]\n[node name="Derived" instance=ExtResource("1")]\n',
        )
        self.invoke("node", "add", "derived.tscn", "Node", "No", code=4)

    def test_import_frames_and_pack(self):
        self.write(
            "grid.svg",
            '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="30"><rect width="80" height="30" fill="blue"/></svg>',
        )
        self.write(
            "export_presets.cfg",
            '[preset.0]\nname="Test Pack"\nplatform="Linux"\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\nscript_export_mode=2\n[preset.0.options]\nbinary_format/architecture="x86_64"\n',
        )
        self.sample()
        self.invoke("import")
        a = self.invoke(
            "animation",
            "create",
            "walk.tres",
            "--sheet",
            "grid.svg",
            "--grid",
            "4x1",
            "--clips",
            '{"walk":{"frames":[0,1,2,3]}}',
        )
        self.assertEqual(a["animations"]["walk"], 4)
        self.invoke(
            "animation",
            "create",
            "bad.tres",
            "--sheet",
            "grid.svg",
            "--grid",
            "4x1",
            "--clips",
            '{"walk":{"frames":[4]}}',
            code=2,
        )
        self.invoke(
            "node",
            "add",
            "world.tscn",
            "AnimatedSprite2D",
            "Preview",
            "--props",
            '{"sprite_frames":{"$res":"walk.tres"},"animation":"walk"}',
        )
        self.invoke("export", "Test Pack", "demo.pck")
        self.assertGreater((self.work / "demo.pck").stat().st_size, 100)

    def test_dynamic_tree_and_input(self):
        self.sample("panel")
        self.write(
            "spawn.gd",
            """extends Control
func _ready():
	var n = Label.new()
	n.name = "Status"
	n.text = "Waiting"
	add_child(n)
func _input(e):
	if e.is_action_pressed("ui_accept"):
		$Status.text = "Done"
""",
        )
        self.invoke("node", "set", "world.tscn", ".", '{"script":{"$res":"spawn.gd"}}')
        self.assertIn("ui_accept", self.invoke("input", "list", "--search", "accept")["items"])
        self.invoke("scene", "inspect", "world.tscn", "--at", "Status", code=4)
        sample = ["probe", "--frames", 3, "--at", "Status", "--props", "text"]
        self.assertEqual(self.invoke(*sample)["items"][0]["values"]["text"], "Waiting")
        events = '[{"frame":1,"action":"ui_accept","pressed":true}]'
        self.assertEqual(
            self.invoke(*sample, "--inputs", events)["items"][0]["values"]["text"], "Done"
        )
        self.invoke(*sample, "--inputs", events.replace("ui_accept", "unknown_input"), code=4)
        self.invoke(*sample, "--inputs", events.replace("1", "5"), code=2)
        self.invoke("probe", "--at", "Missing", code=4)

    def test_jobs_and_failure_detection(self):
        self.sample()
        for path in ("summary.gd", "smoke.gd"):
            shutil.copy(EX / path, self.root / path)
        shutil.copy(EX / "jobs.json", self.root / ".gdai.json")
        self.assertEqual(self.invoke("task", "summary")["result"]["Node2D"], 2)
        self.assertEqual(self.invoke("test", "all")["passed"], 1)
        self.assertEqual(self.invoke("test", "list")["items"], ["smoke"])
        self.assertEqual(
            self.invoke("test", "smoke.gd", "--", "res://world.tscn")["items"][0]["passes"], 1
        )
        self.write(
            "error.gd",
            'extends SceneTree\nfunc _initialize():\n\tpush_error("fixture failure")\n\tquit(0)\n',
        )
        e = self.invoke("test", "error.gd", "--log", "run.log", code=4)
        self.assertEqual(e["exit"], 0)
        self.assertIn("fixture failure", (self.work / "run.log").read_text())
        self.write("hang.gd", "extends SceneTree\n")
        self.invoke("test", "hang.gd", "--timeout", 1, code=4)

    @unittest.skipUnless(os.environ.get("GDAI_VISUAL"), "set GDAI_VISUAL=1 on a desktop")
    def test_render_inputs_and_movie(self):
        self.sample("panel")
        self.write(
            "react.gd",
            'extends Control\nfunc _input(e):\n\tif e.is_action_pressed("ui_accept"):\n\t\t$Panel.color=Color.RED\n',
        )
        self.invoke("node", "set", "world.tscn", ".", '{"script":{"$res":"react.gd"}}')
        self.invoke("screenshot", "before.png", "--frames", 6)
        self.invoke(
            "screenshot",
            "after.png",
            "--frames",
            6,
            "--inputs",
            '[{"frame":1,"action":"ui_accept","pressed":true}]',
        )
        self.assertEqual(
            self.invoke("compare", "before.png", "before.png", "--max-ratio", 0)["ratio"], 0
        )
        self.assertGreater(
            self.invoke("compare", "before.png", "after.png", "--max-ratio", 0, code=4)["ratio"], 0
        )
        self.invoke("record", "movie.mp4", "--frames", 12, "--fps", 30)
        count = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v",
                "-show_entries",
                "stream=nb_frames",
                "-of",
                "csv=p=0",
                self.work / "movie.mp4",
            ]
        )
        self.assertEqual(int(count), 12)

    @unittest.skipUnless(os.environ.get("GDAI_EDITOR"), "set GDAI_EDITOR=1 for editor integration")
    def test_editor(self):
        self.sample()
        self.invoke("editor", "install")
        self.invoke("editor", "install")
        with (self.root / "project.godot").open("a") as f:
            f.write(
                '\n[editor_plugins]\nenabled=PackedStringArray("res://addons/gdai/plugin.cfg")\n'
            )
        exe = self.invoke("doctor")["executable"]
        proc = subprocess.Popen(
            [
                exe,
                "--headless",
                "--editor",
                "--path",
                str(self.root),
                "--max-fps",
                "60",
                "--quit-after",
                "480",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(120):
                if (self.root / ".godot/gdai/session").exists():
                    break
                time.sleep(0.05)
            self.assertEqual(self.invoke("editor", "status")["pid"], proc.pid)
            self.invoke("editor", "open", "world.tscn")
            self.invoke("editor", "select", "Rig")
            self.assertEqual(self.invoke("editor", "selected")["items"], [["Rig", "Node2D"]])
            self.invoke("editor", "set", "Rig", '{"position":[21,22]}')
            self.invoke("editor", "save")
            self.assertEqual(
                self.invoke("node", "get", "world.tscn", "Rig", "position")["values"]["position"],
                [21, 22],
            )
            log = proc.communicate(timeout=20)[0]
            self.assertNotIn(b"ERROR:", log, log[-1000:])
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.communicate()


if __name__ == "__main__":
    unittest.main()
