"""本地 FastH3 单镜任务。只把验证过的成片移入项目，按版本续跑。"""
import hashlib
import json
import re
import secrets
import subprocess
from pathlib import Path

FASTH3 = Path("D:/ai-tools/FastH3")
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STYLES = {"真人": "cinematic live action, natural skin texture",
          "动漫": "hand-drawn 2D anime, clean linework and cel shading"}


def _prompt(shot, style):
    text = " ".join((shot.get("prompt", "").strip() or shot["action"]).split())
    if not text:
        raise ValueError("请填写镜头动作或提示词")
    if text.startswith("subject_definitions:") and "non_diegetic_music:" in text:
        return text
    actor = " ".join(shot.get("actor", "").split()) or "the main subject"
    return (f"subject_definitions: <Subject 1> is {actor} in <Picture 1>. "
            f"summary: [reference generation] One continuous vertical shot, {STYLES[style]}. "
            "retention_analysis: <Subject 1> (appears in [Shot 1]): preserve the identity, "
            "clothing, colors and proportions in <Picture 1>. "
            f"detailed_description: [Shot 1] {text} Hold the final pose briefly. No cuts or text. "
            "overall_soundscape: Natural ambient sound and subtle movement, no voices. "
            "non_diegetic_music: N/A")


def _valid(path):
    if not path.is_file():
        return False
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                            "-show_entries", "stream=width,height,duration,nb_read_frames",
                            "-of", "json", str(path)], capture_output=True, timeout=30, creationflags=HIDDEN)
    if probe.returncode or probe.stderr:
        return False
    try:
        video = json.loads(probe.stdout)["streams"][0]
        return (video["width"] == 576 and video["height"] == 1024
                and int(video["nb_read_frames"]) == 107 and abs(float(video["duration"]) - 107/24) < 0.01)
    except (KeyError, TypeError, ValueError, IndexError):
        return False


def render_shot(folder: Path, shot: dict, style: str, reference: Path,
                dry_run: bool = False, retake: bool = False) -> dict:
    sid = shot["id"]
    if style not in STYLES or not re.fullmatch(r"E[0-9]{3,8}-S[0-9]{3,8}", sid):
        raise ValueError("镜号或风格无效")
    reference = reference.resolve()
    if reference.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"} or not reference.is_file():
        raise ValueError("请绑定本地参考图")
    params = json.loads((FASTH3 / "sample576.json").read_text(encoding="utf-8-sig"))
    params.update(model_type="minimax_h3_fasth3_omni_nvfp4", resolution="576x1024", video_length=107,
                  prompt=_prompt(shot, style), prompt_enhancer="", num_inference_steps=8, batch_size=1,
                  repeat_generation=1, config="text_encoder=distilled_4b, video_vae=lightvae_int8",
                  image_refs=[hashlib.sha256(reference.read_bytes()).hexdigest()])
    inputs = [sid, style, shot.get("actor"), shot.get("action"), shot.get("dialogue"), params]
    key = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    takes = folder / "renders" / f"{sid}_{style}_{key[:20]}"
    takes.mkdir(parents=True, exist_ok=True)
    last = max((int(p.stem) for p in takes.glob("*.mp4") if p.stem.isdecimal()), default=0)
    cached = bool(last and not retake and not dry_run and _valid(takes / f"{last:04}.mp4"))
    number = last if cached or (dry_run and last and not retake) else last + 1
    seed = (int(key[:8], 16) + number) % 2147483647
    movie = takes / f"{number:04}.mp4"
    log = takes / ("preflight.log" if dry_run else f"{number:04}.log")
    result = dict(path="" if dry_run else movie.relative_to(folder).as_posix(), seed=seed,
                  cached=cached, dry_run=dry_run, log=log.relative_to(folder).as_posix())
    if cached:
        return result

    # offline.cmd 会把参数再交给 cmd.exe，仅传安装路径和随机文件名。
    name = "studio_" + secrets.token_hex(12)
    params.update(image_refs=[str(reference)], seed=seed, output_filename=name)
    task = FASTH3 / "outputs" / (name + ".json")
    task.parent.mkdir(exist_ok=True)
    task.write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf8")
    args = ["cmd.exe", "/D", "/C", str(FASTH3 / "offline.cmd"), "--process", str(task)]
    if dry_run:
        args.append("--dry-run")
    try:
        with log.open("wb") as output:
            job = subprocess.run(args, cwd=FASTH3, stdout=output, stderr=subprocess.STDOUT, creationflags=HIDDEN)
    finally:
        task.replace(log.with_suffix(".json"))
    report = log.read_text(encoding="utf8", errors="replace")
    marker = "Validation complete. 1/1 task(s) valid." if dry_run else "Queue completed: 1/1 tasks"
    if job.returncode or marker not in report or f"[load_settings] Loaded image: {reference}" not in report:
        raise RuntimeError(f"FastH3 未成功加载参考图或任务失败，请查看 {log}")
    if not dry_run:
        source = task.with_suffix(".mp4")
        if not _valid(source):
            raise RuntimeError(f"FastH3 成片缺失或尺寸、帧数、时长异常，请查看 {log}")
        source.rename(movie)
    return result
