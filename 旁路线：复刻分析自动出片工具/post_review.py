import argparse
import json
import math
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import analyzer


def configure_stdio():
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


configure_stdio()


def run(cmd, check=True):
    p = subprocess.run(
        [str(item) for item in cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(str(x) for x in cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p.stdout, p.stderr, p.returncode


def seconds_label(seconds):
    seconds = max(0, float(seconds or 0))
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}h{m:02d}m{s:02d}s"
    return f"{m:02d}m{s:02d}s"


def probe(video):
    data = analyzer.ffprobe_json(str(video))
    return analyzer.extract_media_info(data, str(video))


def sample_times(duration, count=8):
    duration = max(0.0, float(duration or 0))
    if duration <= 0:
        return []
    count = max(3, min(int(count), 12))
    if duration <= count:
        return [round(i, 2) for i in range(int(duration))]
    return [round((duration * (i + 0.5)) / count, 2) for i in range(count)]


def extract_review_frames(video, outdir, count=8):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    info = probe(video)
    rows = []
    for index, t in enumerate(sample_times(info.get("duration_seconds", 0), count=count), 1):
        out = outdir / f"review_{index:02d}_{seconds_label(t)}.jpg"
        cmd = [
            analyzer.tool_cmd("ffmpeg"),
            "-y",
            "-ss",
            f"{t:.2f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-vf",
            "scale=360:-2",
            "-q:v",
            "4",
            str(out),
        ]
        run(cmd, check=False)
        rows.append({
            "index": index,
            "time": t,
            "time_label": seconds_label(t),
            "path": str(out),
            "ok": out.exists() and out.stat().st_size > 0,
        })
    return rows


def make_contact_sheet(frame_rows, out_jpg, columns=4):
    existing = [row for row in frame_rows if row.get("ok") and Path(row.get("path", "")).exists()]
    if not existing:
        return ""
    out_jpg = Path(out_jpg)
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    txt = out_jpg.with_suffix(".txt")
    txt.write_text("\n".join([f"file '{Path(row['path']).as_posix()}'" for row in existing]), encoding="utf-8")
    rows = max(1, math.ceil(len(existing) / max(1, columns)))
    vf = f"scale=320:-2,tile={columns}x{rows}"
    cmd = [
        analyzer.tool_cmd("ffmpeg"),
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(txt),
        "-frames:v",
        "1",
        "-vf",
        vf,
        "-q:v",
        "4",
        str(out_jpg),
    ]
    run(cmd, check=False)
    return str(out_jpg) if out_jpg.exists() and out_jpg.stat().st_size > 0 else ""


def detect_black(video):
    cmd = [
        analyzer.tool_cmd("ffmpeg"),
        "-hide_banner",
        "-i",
        str(video),
        "-vf",
        "blackdetect=d=0.35:pix_th=0.10",
        "-an",
        "-f",
        "null",
        "-",
    ]
    _, err, _ = run(cmd, check=False)
    rows = []
    for line in (err or "").splitlines():
        match = re.search(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)", line)
        if match:
            rows.append({
                "start": round(float(match.group(1)), 2),
                "end": round(float(match.group(2)), 2),
                "duration": round(float(match.group(3)), 2),
            })
    return rows


def detect_freeze(video):
    cmd = [
        analyzer.tool_cmd("ffmpeg"),
        "-hide_banner",
        "-i",
        str(video),
        "-vf",
        "freezedetect=n=0.003:d=1.2",
        "-an",
        "-f",
        "null",
        "-",
    ]
    _, err, _ = run(cmd, check=False)
    rows = []
    starts = []
    for line in (err or "").splitlines():
        start_match = re.search(r"lavfi\.freezedetect\.freeze_start:\s*([0-9.]+)", line)
        end_match = re.search(r"lavfi\.freezedetect\.freeze_end:\s*([0-9.]+)", line)
        if start_match:
            starts.append(float(start_match.group(1)))
        if end_match and starts:
            start = starts.pop(0)
            end = float(end_match.group(1))
            rows.append({
                "start": round(start, 2),
                "end": round(end, 2),
                "duration": round(max(0.0, end - start), 2),
            })
    return rows


def audio_stats(video):
    cmd = [
        analyzer.tool_cmd("ffmpeg"),
        "-hide_banner",
        "-i",
        str(video),
        "-af",
        "volumedetect",
        "-vn",
        "-sn",
        "-f",
        "null",
        "-",
    ]
    _, err, _ = run(cmd, check=False)
    mean = None
    maxv = None
    for line in (err or "").splitlines():
        if "mean_volume:" in line:
            try:
                mean = float(line.split("mean_volume:")[1].strip().split()[0])
            except Exception:
                pass
        if "max_volume:" in line:
            try:
                maxv = float(line.split("max_volume:")[1].strip().split()[0])
            except Exception:
                pass
    return {
        "mean_volume_db": mean,
        "max_volume_db": maxv,
    }


def total_duration(rows):
    return round(sum(max(0.0, float(row.get("duration", 0))) for row in rows or []), 2)


def review_video(video, outdir, expected_min=10, expected_max=75, target_width=720, target_height=1280):
    video = Path(video)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    info = probe(video)
    frames = extract_review_frames(video, outdir / "frames")
    sheet = make_contact_sheet(frames, outdir / "review_contact_sheet.jpg")
    black = detect_black(video)
    freeze = detect_freeze(video)
    audio = audio_stats(video)
    checks = []
    duration = float(info.get("duration_seconds") or 0)
    if info.get("width") != target_width or info.get("height") != target_height:
        checks.append({
            "level": "error",
            "code": "bad_canvas",
            "message": f"输出尺寸 {info.get('width')}x{info.get('height')}，不是 {target_width}x{target_height}。",
        })
    if duration < expected_min:
        checks.append({"level": "error", "code": "too_short", "message": f"成片太短：{duration:.1f} 秒。"})
    if duration > expected_max * 1.25:
        checks.append({"level": "error", "code": "far_too_long", "message": f"成片严重超长：{duration:.1f} 秒，目标上限 {expected_max:.1f} 秒。"})
    elif duration > expected_max:
        checks.append({"level": "warning", "code": "too_long", "message": f"成片偏长：{duration:.1f} 秒。"})
    black_total = total_duration(black)
    freeze_total = total_duration(freeze)
    if black_total > max(1.2, duration * 0.08):
        checks.append({"level": "error", "code": "too_much_black", "message": f"黑屏累计 {black_total} 秒。"})
    if freeze_total > max(2.0, duration * 0.18):
        checks.append({"level": "warning", "code": "too_much_freeze", "message": f"静止画面累计 {freeze_total} 秒。"})
    if not info.get("has_audio"):
        checks.append({"level": "error", "code": "no_audio", "message": "成片没有音频流。"})
    elif audio.get("mean_volume_db") is not None and audio["mean_volume_db"] < -42:
        checks.append({"level": "warning", "code": "audio_too_low", "message": f"平均音量偏低：{audio['mean_volume_db']} dB。"})
    if not sheet:
        checks.append({"level": "warning", "code": "no_contact_sheet", "message": "没有生成复看抽帧图。"})
    error_count = sum(1 for item in checks if item.get("level") == "error")
    warning_count = sum(1 for item in checks if item.get("level") == "warning")
    score = 100 - error_count * 25 - warning_count * 8
    score = max(0, min(100, score))
    if error_count:
        verdict = "reject"
    elif score >= 84:
        verdict = "pass"
    elif score >= 65:
        verdict = "limited"
    else:
        verdict = "reject"
    report = {
        "video": str(video),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "media_info": info,
        "frames": frames,
        "contact_sheet": sheet,
        "black_segments": black,
        "freeze_segments": freeze,
        "audio_stats": audio,
        "checks": checks,
        "score": score,
        "verdict": verdict,
    }
    (outdir / "post_review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "post_review.md").write_text(to_markdown(report), encoding="utf-8")
    return report


def to_markdown(report):
    lines = [
        "# 成片自动复看",
        "",
        f"- 结论：{report.get('verdict')} / {report.get('score')} 分",
        f"- 视频：{report.get('video')}",
        f"- 抽帧证据图：{report.get('contact_sheet') or '未生成'}",
        "",
        "## 检查项",
    ]
    if report.get("checks"):
        for item in report.get("checks", []):
            lines.append(f"- [{item.get('level')}] {item.get('message')}")
    else:
        lines.append("- 暂未发现明显问题。")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="成片后自动复看")
    parser.add_argument("video")
    parser.add_argument("--outdir", default="")
    parser.add_argument("--expected-min", type=float, default=10)
    parser.add_argument("--expected-max", type=float, default=75)
    args = parser.parse_args()
    video = Path(args.video)
    if not video.exists():
        raise SystemExit(f"video not found: {video}")
    outdir = Path(args.outdir) if args.outdir else video.with_suffix("")
    report = review_video(video, outdir, expected_min=args.expected_min, expected_max=args.expected_max)
    print(json.dumps({
        "ok": True,
        "outdir": str(outdir),
        "json": str(Path(outdir) / "post_review.json"),
        "report": str(Path(outdir) / "post_review.md"),
        "verdict": report.get("verdict"),
        "score": report.get("score"),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
