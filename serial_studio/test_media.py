"""Local integration tests. Only the GPU speech service is replaced."""
import io
import json
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import media


def wav(seconds=0.6):
    raw = io.BytesIO()
    with wave.open(raw, "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", ""))
        out.writeframes(b"\x01\x05" * round(24000 * seconds))
    return raw.getvalue()


class MediaTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "试片 & test"
        self.folder.mkdir()
        self.ref = self.folder / "样音.wav"
        self.ref.write_bytes(wav())
        self.take = dict(approved=True, offset=0.25, path="原片.mp4")
        self.shot = dict(id="E001-S001", actor="掌柜", seconds=1.25,
                         dialogue="谁在敲门？", takes={"动漫": self.take})
        self.episode = dict(id="E001", shots=[self.shot])

    def video(self):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=288x512:r=24",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-c:v", "libx264",
                        "-c:a", "aac", self.folder / "原片.mp4"], check=True)

    def test_local_dub_returns_valid_wav_only(self):
        def local(req, **kwargs):
            self.assertEqual(req.full_url, "http://127.0.0.1:50000/generate")
            self.assertEqual(json.loads(req.data), dict(text="谁在敲门？", ref_text="样音",
                                                       ref_wav=str(self.ref)))
            return io.BytesIO(wav())
        with patch.object(media.client, "open", local):
            out = media.dub(self.folder, self.shot, self.ref, "样音")
            self.assertEqual(out.read_bytes(), wav())
        with patch.object(media.client, "open", return_value=io.BytesIO(b"error")):
            with self.assertRaises(ValueError):
                media.dub(self.folder, self.shot, self.ref, "样音")
        self.assertEqual(out.read_bytes(), wav())

    def test_dub_rejects_short_response_before_saving(self):
        with patch.object(media.client, "open", return_value=io.BytesIO(wav(0.6)[:-4])):
            with self.assertRaises(ValueError):
                media.dub(self.folder, self.shot, self.ref, "样音")
        self.assertEqual(list(self.folder.glob("*.wav")), [self.ref])

    def test_missing_original_audio_explicitly_requires_voice(self):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=288x512:r=24",
                        "-t", "2", "-c:v", "libx264", self.folder / "原片.mp4"], check=True)
        with self.assertRaisesRegex(ValueError, "原声"):
            media.compose(self.folder, self.episode, "动漫")
        self.shot["voice"] = self.ref.name
        out = media.compose(self.folder, self.episode, "动漫")
        self.assertTrue(out.is_file())

    def test_only_approved_in_project_and_no_cutoff(self):
        self.take["approved"] = False
        with self.assertRaisesRegex(ValueError, "E001-S001"):
            media.compose(self.folder, self.episode, "动漫")
        self.take.update(approved=True, path="../escape.mp4")
        with self.assertRaises(ValueError):
            media.compose(self.folder, self.episode, "动漫")
        self.video()
        self.take["path"] = "原片.mp4"
        self.shot["voice"] = self.ref.name
        self.ref.write_bytes(wav(1.5))
        with self.assertRaisesRegex(ValueError, "配音"):
            media.compose(self.folder, self.episode, "动漫")
        self.assertFalse(list(self.folder.rglob("*.srt")))

    def test_real_encode_with_original_audio_dub_and_timed_subtitles(self):
        self.video()
        second = dict(self.shot, id="E001-S002", dialogue="是我。", voice=self.ref.name)
        self.episode["shots"].append(second)
        out = media.compose(self.folder, self.episode, "动漫")
        info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                                  "-of", "json", out]))
        video, audio = info["streams"]
        self.assertEqual((video["width"], video["height"], video["codec_name"], video["nb_frames"]),
                         (1080, 1920, "h264", "60"))
        self.assertEqual(audio["codec_name"], "aac")
        self.assertAlmostEqual(float(audio["duration"]), 2.50, delta=0.05)
        srt = out.with_suffix(".srt").read_text(encoding="utf8")
        self.assertIn("00:00:00,000 --> 00:00:01,250\n谁在敲门？", srt)
        self.assertIn("00:00:01,250 --> 00:00:01,850\n是我。", srt)
