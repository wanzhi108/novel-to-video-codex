"""CosyVoice2 本地配音、逐镜剪辑与字幕交付。"""
import io
import json
import re
import secrets
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from urllib.request import Request

from local_llm import TTS, client

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from post.subtitles import Timing, to_ass, to_srt

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _duration(raw):
    try:
        with wave.open(io.BytesIO(raw)) as f:
            frames = f.getnframes()
            if not frames or len(f.readframes(frames)) != frames * f.getnchannels() * f.getsampwidth():
                raise ValueError("WAV 音频为空或不完整")
            return frames / f.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError) as e:
        raise ValueError("无法读取 WAV 音频") from e


def dub(folder, shot, reference, transcript):
    text = shot["dialogue"].strip()
    if not text or len(text) > 500 or not transcript.strip():
        raise ValueError("请填写样音转写和 1 至 500 字台词")
    if reference.suffix.lower() != ".wav" or not reference.is_file():
        raise ValueError("缺少授权 WAV 样音")
    body = dict(text=text, ref_text=transcript.strip(), ref_wav=str(reference.resolve()))
    req = Request(TTS + "/generate", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with client.open(req, timeout=600) as resp:
        raw = resp.read()
    _duration(raw)
    path = folder / ("voice_" + secrets.token_hex(8) + ".wav")
    path.write_bytes(raw)
    return path


def _file(folder, name, ext):
    if not name or ":" in name or "\\" in name:
        raise ValueError("无效素材路径")
    path = (folder / name).resolve()
    if not path.is_relative_to(folder.resolve()) or path.suffix.lower() != ext or not path.is_file():
        raise ValueError(f"素材缺失或路径越界：{name}")
    return path


def _probe(path):
    result = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                             "-show_entries", "stream=codec_type,duration,nb_frames",
                             "-of", "json", path], capture_output=True, timeout=30, creationflags=HIDDEN)
    if result.returncode or result.stderr:
        raise ValueError(f"缺少有效视频：{path.name}")
    return {s["codec_type"]: s for s in json.loads(result.stdout)["streams"]}


def compose(folder, episode, style):
    shots = episode["shots"]
    if not shots or style not in ("动漫", "真人") or not re.fullmatch(r"E[0-9]+", episode["id"]):
        raise ValueError("集号、风格或分镜无效")
    inputs, filters, pairs, times, lines = [], [], [], [], []
    frames = index = 0
    for i, shot in enumerate(shots):
        sid = shot["id"]
        take = shot.get("takes", {}).get(style, {})
        if not take.get("approved"):
            raise ValueError(f"{sid} 尚未采用{style}镜头")
        video = _file(folder, take["path"], ".mp4")
        start, length = float(take.get("offset", 0)), float(shot["seconds"])
        info = _probe(video)
        if not (start >= 0 and 1 <= length <= 4.4 and
                start + length <= float(info.get("video", {}).get("duration", 0)) + 0.001):
            raise ValueError(f"{sid} 镜头时长不足，请调整入点或取用秒数")
        n = round(length * 24)
        seconds = n / 24
        samples = n * 2000
        inputs.extend(["-threads", "1", "-protocol_whitelist", "file", "-i", video])
        filters.append(f"[{index}:v]trim=start_frame={round(start*24)}:end_frame={round(start*24)+n},"
                       f"setpts=PTS-STARTPTS,fps=24,setsar=1[v{i}]")
        if "audio" not in info and not shot.get("voice"):
            raise ValueError(f"{sid} 缺少原声音轨，请检查原片或补配音")
        source = (f"[{index}:a]atrim=start={round(start*24)/24},asetpts=PTS-STARTPTS,"
                  "aresample=48000,aformat=channel_layouts=stereo" if "audio" in info
                  else "anullsrc=r=48000:cl=stereo")
        index += 1
        source += f",apad,atrim=end_sample={samples}"
        line = " ".join(shot.get("dialogue", "").split())
        if shot.get("voice"):
            wav = _file(folder, shot["voice"], ".wav")
            spoken = _duration(wav.read_bytes())
            if spoken > seconds:
                raise ValueError(f"{sid} 配音长 {spoken:.2f} 秒，超出镜头 {spoken-seconds:.2f} 秒，请拆句或延长镜头")
            inputs.extend(["-protocol_whitelist", "file", "-i", wav])
            filters.append(source + f",volume=0.18[amb{i}]")
            source = f"[amb{i}][{index}:a]amix=inputs=2:duration=first:normalize=0,alimiter=latency=1"
            index += 1
        else:
            spoken = seconds
        filters.append(source + f"[a{i}]")
        pairs.append(f"[v{i}][a{i}]")
        if line:
            times.append(Timing(frames / 24, frames / 24 + spoken))
            lines.append(line)
        frames += n

    subs = ",ass=captions.ass" if lines else ""
    filters.extend(["".join(pairs) + f"concat=n={len(shots)}:v=1:a=1[cut][audio]",
                    f"[cut]scale=1080:1920:flags=lanczos,setsar=1{subs}[video]"])
    out = folder / f"{episode['id']}_{style}_{secrets.token_hex(4)}.mp4"
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        work = Path(temp).resolve()
        # 台词中的花括号和反斜线不能被解释为 ASS 样式或换行。
        escaped = [s.translate(str.maketrans("{}\\", "｛｝＼")) for s in lines]
        ass = to_ass(times, escaped, width=576, height=1024).replace("WrapStyle: 2", "WrapStyle: 0")
        (work / "captions.ass").write_text(ass.replace(",60,60,30,1", ",40,40,144,1"), encoding="utf8")
        (work / "cut.txt").write_text(";\n".join(filters), encoding="utf8")
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-xerror", *inputs, "-filter_complex_threads", "2",
               "-filter_complex_script", "cut.txt", "-map", "[video]", "-map", "[audio]",
               "-c:v", "libx264", "-crf", "17", "-preset", "fast", "-pix_fmt", "yuv420p",
               "-r", "24", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "cut.mp4"]
        result = subprocess.run(cmd, cwd=work, capture_output=True, creationflags=HIDDEN, timeout=3600)
        if result.returncode:
            raise RuntimeError("剪辑失败：" + result.stderr.decode("utf8", "replace")[-600:])
        info = _probe(work / "cut.mp4")
        if int(info["video"]["nb_frames"]) != frames or abs(float(info["audio"]["duration"]) - frames/24) > 0.05:
            raise RuntimeError("导出音画长度异常，请检查原片")
        (work / "cut.mp4").rename(out)
    out.with_suffix(".srt").write_text(to_srt(times, lines), encoding="utf8")
    return out
