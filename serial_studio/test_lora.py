import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from safetensors.numpy import save_file
import local_llm
import lora


class LoraTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.enterContext(patch.object(lora, "LORAS", self.folder))
        self.base = "lora_unet_down_blocks_1_attentions_0_transformer_blocks_0_attn2_to_k"
        self.weights("角色")

    def weights(self, name, width=2048, rank=2):
        save_file({self.base+".lora_down.weight": np.zeros((2, width), dtype="f2"),
                   self.base+".lora_up.weight": np.zeros((640, rank), dtype="f2")},
                  self.folder / (name+".safetensors"))

    def test_only_compatible_weights(self):
        self.weights("SD15", width=768)
        self.weights("坏配对", rank=3)
        self.base = "diffusion_model.transformer_blocks.0.audio_attn2.to_k"
        self.weights("LTX")
        (self.folder/"broken.safetensors").write_bytes(b"bad")
        for style in ("真人", "动漫"):
            self.assertEqual(lora.available(style), ["角色.safetensors"])

    def test_live_trial_is_not_offered_for_anime(self):
        self.weights("ye_xuanji_realvisxl_trial")
        self.assertEqual(len(lora.available("真人")),2)
        self.assertEqual(lora.available("动漫"),["角色.safetensors"])

    def test_reject_before_service_starts(self):
        with patch.object(local_llm, "ensure") as start:
            for name, weight in [("../角色.safetensors", .5), ("角色.safetensors", float("nan")),
                                 ("角色.safetensors", 1.5), ("不存在", .5)]:
                with self.assertRaises(ValueError):
                    local_llm.paint(self.folder,"真人","test",1,lora=name,strength=weight)
            start.assert_not_called()

    def test_wiring(self):
        with patch.object(local_llm, "ensure"), patch.object(local_llm, "request", side_effect=StopIteration) as req:
            for name, link in [("", "1"), ("角色.safetensors", "8")]:
                with self.assertRaises(StopIteration):
                    local_llm.paint(self.folder,"动漫","test",1,lora=name)
                graph = req.call_args.args[1]["prompt"]
                self.assertEqual(graph["5"]["inputs"]["model"], [link,0])
                self.assertEqual(graph["2"]["inputs"]["clip"], [link,1])
                self.assertEqual(graph["3"]["inputs"]["clip"], [link,1])
                self.assertEqual(graph["6"]["inputs"]["vae"], ["1",2])
                self.assertEqual("8" in graph, bool(name))
            self.assertEqual(graph["8"]["class_type"], "LoraLoader")
            self.assertEqual(graph["8"]["inputs"]["strength_clip"], 0.65)
            self.assertEqual(graph["8"]["inputs"]["strength_model"], 0.65)
