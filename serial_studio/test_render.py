"""Exercise the local file workflow without running WanGP."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import render


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.base / "outputs").mkdir()
        self.template = self.base / "sample576.json"
        self.template.write_text('{"flow_shift":12.0}', encoding="utf8")
        self.folder = self.base / "连载 & 试片"
        self.folder.mkdir()
        self.ref = self.folder / "人物 & 服装.png"
        self.ref.write_bytes(b"reference")
        self.shot = dict(id="E001-S001", actor="掌柜", action="低头", prompt="抬眼 & %TEMP%",
                         dialogue="谁？", seconds=3)
        self.jobs = []
        self.loaded = True
        self.enterContext(patch.object(render, "FASTH3", self.base))
        self.enterContext(patch("subprocess.run", self.process))

    def process(self, args, **kwargs):
        if args[0] == "ffprobe":
            valid = Path(args[-1]).read_bytes() == b"movie"
            stream = dict(width=576, height=1024, duration="4.458008" if valid else "1.2", nb_read_frames="107")
            return subprocess.CompletedProcess(args, 0, json.dumps(dict(streams=[stream])), "")
        self.assertIn("offline.cmd", str(args))
        self.assertFalse(kwargs.get("shell"))
        self.assertNotIn("&", str(args))
        params = json.loads(Path(args[args.index("--process")+1]).read_text(encoding="utf8"))
        self.jobs.append(params)
        if self.loaded:
            kwargs["stdout"].write(f"[load_settings] Loaded image: {self.ref}\n".encode())
        if "--dry-run" in args:
            kwargs["stdout"].write(b"[DRY-RUN] Validation complete. 1/1 task(s) valid.\n")
        else:
            kwargs["stdout"].write(b"Queue completed: 1/1 tasks in 1m 34s\n")
            (self.base / "outputs" / params["output_filename"]).with_suffix(".mp4").write_bytes(b"movie")
        return subprocess.CompletedProcess(args, 0)

    def make(self, style="动漫", **kwargs):
        return render.render_shot(self.folder, self.shot, style, self.ref, **kwargs)

    def test_single_reference_preflight(self):
        check = self.make(dry_run=True)
        self.assertTrue(check["dry_run"])
        self.assertFalse(check["path"])
        self.assertTrue((self.folder / check["log"]).exists())
        params, = self.jobs
        self.assertEqual(params["image_refs"], [str(self.ref)])
        self.assertIn("抬眼", params["prompt"])
        self.assertNotIn("低头", params["prompt"])
        for part in ("subject_definitions:", "summary:", "retention_analysis:", "detailed_description:",
                     "overall_soundscape:", "non_diegetic_music:", "<Picture 1>"):
            self.assertIn(part, params["prompt"])
        self.assertEqual(params["model_type"], "minimax_h3_fasth3_omni_nvfp4")
        self.assertEqual((params["resolution"], params["video_length"], params["num_inference_steps"],
                          params["prompt_enhancer"]), ("576x1024", 107, 8, ""))
        self.assertIn("lightvae_int8", params["config"])
        self.assertEqual(check["seed"], self.make()["seed"])

    def test_resume_and_retake(self):
        first = self.make()
        self.shot.update(seconds=2.5, takes={"动漫": first})
        self.assertEqual(self.make(), dict(first, cached=True))
        other = self.make(retake=True)
        self.assertNotEqual(other["seed"], first["seed"])
        self.assertNotEqual(other["path"], first["path"])
        self.assertTrue((self.folder / first["path"]).is_file())
        self.assertEqual(self.make(), dict(other, cached=True))
        self.assertEqual(len(self.jobs), 2)
        (self.folder / other["path"]).write_bytes(b"truncated")
        self.assertFalse(self.make()["cached"])

    def test_cache_tracks_reference_style_settings_and_prompt(self):
        self.make()
        self.assertFalse(self.make("真人")["cached"])
        self.ref.write_bytes(b"new")
        self.assertFalse(self.make()["cached"])
        self.template.write_text('{"flow_shift":11.0}', encoding="utf8")
        self.assertFalse(self.make()["cached"])
        self.shot["prompt"] = ""
        self.assertFalse(self.make()["cached"])
        self.assertIn("低头", self.jobs[-1]["prompt"])

    def test_reject_unsafe_paths_and_unloaded_image(self):
        with self.assertRaises(ValueError):
            self.make("../动漫")
        self.loaded = False
        with self.assertRaises(RuntimeError):
            self.make(dry_run=True)
        self.shot["id"] = "../.."
        with self.assertRaises(ValueError):
            self.make()
