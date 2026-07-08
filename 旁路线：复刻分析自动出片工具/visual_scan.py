import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import analyzer


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUNS_DIR = SCRIPT_DIR / "runs"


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


def safe_slug(text):
    text = re.sub(r"[^\w\-\u4e00-\u9fff]+", "-", str(text), flags=re.UNICODE)
    return text.strip("-")[:90] or "visual-scan"


def seconds_label(seconds):
    seconds = max(0, float(seconds or 0))
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}h{m:02d}m{s:02d}s"
    return f"{m:02d}m{s:02d}s"


def clamp(value, low, high):
    return max(low, min(high, value))


def normalize_spans(spans, duration):
    normalized = []
    for item in spans or []:
        try:
            start = clamp(float(item.get("start", 0)), 0, duration)
            end = clamp(float(item.get("end", 0)), 0, duration)
        except Exception:
            continue
        if end - start >= 0.8:
            normalized.append({
                "start": round(start, 2),
                "end": round(end, 2),
                "reason": str(item.get("reason", "")).strip(),
            })
    normalized.sort(key=lambda row: row["start"])
    return normalized


def default_scan_spans(duration, max_seconds=240):
    duration = max(0.0, float(duration or 0))
    if duration <= 0:
        return []
    budget = max(20.0, float(max_seconds))
    if duration <= budget:
        return [{"start": 0, "end": duration, "reason": "时长较短，扫描全片"}]

    # Long-form handling: distribute scan budget across the full timeline instead of only the opening.
    if duration <= 900:
        window_count = 4
    elif duration <= 3600:
        window_count = 6
    else:
        window_count = 8
    window_count = max(3, min(window_count, int(max(1, budget // 20))))
    window_length = max(18.0, min(60.0, budget / max(1, window_count)))
    max_start = max(0.0, duration - window_length)
    positions = []
    if window_count == 1:
        positions = [0.0]
    else:
        for index in range(window_count):
            ratio = index / max(1, window_count - 1)
            positions.append(round(max_start * ratio, 2))

    spans = []
    for index, start in enumerate(positions, 1):
        end = min(duration, start + window_length)
        spans.append({
            "start": round(start, 2),
            "end": round(end, 2),
            "reason": f"分段扫描窗口 {index}/{len(positions)}",
        })
    return spans


def span_total(spans):
    return round(sum(max(0.0, float(item["end"]) - float(item["start"])) for item in spans), 2)


def build_sample_times(spans, sample_every=2.0, max_frames=80):
    sample_every = max(0.5, float(sample_every or 2.0))
    spans = spans or []
    if not spans:
        return []
    per_span = []
    for span in spans:
        cursor = float(span["start"])
        end = float(span["end"])
        bucket = []
        while cursor <= end:
            bucket.append(round(cursor, 2))
            cursor += sample_every
        per_span.append(bucket)
    all_times = [t for bucket in per_span for t in bucket]
    if len(all_times) <= max_frames:
        return all_times

    # Fair allocation: every span gets at least some coverage before dense spans consume the whole budget.
    weights = [max(1, len(bucket)) for bucket in per_span]
    total_weight = sum(weights)
    allocations = []
    remaining = max_frames
    for weight in weights:
        alloc = max(1, int(round(max_frames * weight / max(1, total_weight))))
        allocations.append(alloc)
    # Normalize to exact budget.
    while sum(allocations) > max_frames:
        idx = max(range(len(allocations)), key=lambda i: allocations[i])
        if allocations[idx] > 1:
            allocations[idx] -= 1
        else:
            break
    while sum(allocations) < max_frames:
        idx = max(range(len(weights)), key=lambda i: weights[i] - allocations[i])
        allocations[idx] += 1

    selected = []
    for bucket, alloc in zip(per_span, allocations):
        if not bucket:
            continue
        if len(bucket) <= alloc:
            selected.extend(bucket)
            continue
        step = (len(bucket) - 1) / max(1, alloc - 1) if alloc > 1 else len(bucket)
        picked = []
        for i in range(alloc):
            pos = int(round(i * step)) if alloc > 1 else 0
            pos = max(0, min(len(bucket) - 1, pos))
            picked.append(bucket[pos])
        selected.extend(sorted(set(picked)))
    selected = sorted(set(selected))
    if len(selected) > max_frames:
        step = max(1, math.ceil(len(selected) / max_frames))
        selected = selected[::step][:max_frames]
    return selected


def extract_frame(video, time_sec, out_jpg, width=360):
    out_jpg = Path(out_jpg)
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    vf = f"scale={int(width)}:-2"
    cmd = [
        analyzer.tool_cmd("ffmpeg"),
        "-y",
        "-ss",
        f"{float(time_sec):.2f}",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-vf",
        vf,
        "-q:v",
        "4",
        str(out_jpg),
    ]
    run(cmd, check=False)
    return out_jpg.exists() and out_jpg.stat().st_size > 0


def extract_sample_frames(video, spans, frames_dir, sample_every=2.0, max_frames=80):
    frames_dir = Path(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, time_sec in enumerate(build_sample_times(spans, sample_every=sample_every, max_frames=max_frames), 1):
        name = f"frame_{index:03d}_{seconds_label(time_sec)}.jpg"
        out = frames_dir / name
        ok = extract_frame(video, time_sec, out)
        rows.append({
            "index": index,
            "time": time_sec,
            "time_label": seconds_label(time_sec),
            "path": str(out),
            "ok": bool(ok),
        })
    return rows


def make_contact_sheet(frame_rows, out_jpg, columns=5, thumb_width=320):
    existing = [row for row in frame_rows if row.get("ok") and Path(row.get("path", "")).exists()]
    if not existing:
        return ""
    temp_list = Path(out_jpg).with_suffix(".txt")
    temp_list.write_text("\n".join([f"file '{Path(row['path']).as_posix()}'" for row in existing]), encoding="utf-8")
    rows = max(1, math.ceil(len(existing) / max(1, columns)))
    vf = (
        f"scale={thumb_width}:-2,"
        f"drawtext=text='%{{pts\\:hms}}':x=8:y=8:fontsize=18:fontcolor=white:box=1:boxcolor=black@0.55,"
        f"tile={columns}x{rows}"
    )
    cmd = [
        analyzer.tool_cmd("ffmpeg"),
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(temp_list),
        "-frames:v",
        "1",
        "-vf",
        vf,
        "-q:v",
        "4",
        str(out_jpg),
    ]
    run(cmd, check=False)
    if Path(out_jpg).exists() and Path(out_jpg).stat().st_size > 0:
        return str(out_jpg)
    # Some ffmpeg builds dislike concat image sheets; keep individual frames as fallback.
    return ""


def detect_scene_changes(video, spans, threshold=0.22):
    changes = []
    for span in spans:
        start = float(span["start"])
        end = float(span["end"])
        duration = max(0.8, end - start)
        filter_expr = f"select='gt(scene,{float(threshold):.3f})',showinfo"
        cmd = [
            analyzer.tool_cmd("ffmpeg"),
            "-hide_banner",
            "-ss",
            f"{start:.2f}",
            "-i",
            str(video),
            "-t",
            f"{duration:.2f}",
            "-vf",
            filter_expr,
            "-an",
            "-f",
            "null",
            "-",
        ]
        _, err, _ = run(cmd, check=False)
        for line in (err or "").splitlines():
            match = re.search(r"pts_time:([0-9.]+)", line)
            if match:
                try:
                    t = start + float(match.group(1))
                except Exception:
                    continue
                if start <= t <= end:
                    changes.append(round(t, 2))
    unique = []
    for t in sorted(changes):
        if not unique or t - unique[-1] >= 0.75:
            unique.append(t)
    return unique


def detect_black_segments(video, spans):
    rows = []
    for span in spans:
        start = float(span["start"])
        end = float(span["end"])
        duration = max(0.8, end - start)
        cmd = [
            analyzer.tool_cmd("ffmpeg"),
            "-hide_banner",
            "-ss",
            f"{start:.2f}",
            "-i",
            str(video),
            "-t",
            f"{duration:.2f}",
            "-vf",
            "blackdetect=d=0.4:pix_th=0.10",
            "-an",
            "-f",
            "null",
            "-",
        ]
        _, err, _ = run(cmd, check=False)
        for line in (err or "").splitlines():
            match = re.search(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)", line)
            if match:
                rows.append({
                    "start": round(start + float(match.group(1)), 2),
                    "end": round(start + float(match.group(2)), 2),
                    "duration": round(float(match.group(3)), 2),
                })
    return rows


def detect_freeze_segments(video, spans):
    rows = []
    for span in spans:
        start = float(span["start"])
        end = float(span["end"])
        duration = max(0.8, end - start)
        cmd = [
            analyzer.tool_cmd("ffmpeg"),
            "-hide_banner",
            "-ss",
            f"{start:.2f}",
            "-i",
            str(video),
            "-t",
            f"{duration:.2f}",
            "-vf",
            "freezedetect=n=0.003:d=1.0",
            "-an",
            "-f",
            "null",
            "-",
        ]
        _, err, _ = run(cmd, check=False)
        starts = []
        for line in (err or "").splitlines():
            start_match = re.search(r"lavfi\.freezedetect\.freeze_start:\s*([0-9.]+)", line)
            end_match = re.search(r"lavfi\.freezedetect\.freeze_end:\s*([0-9.]+)", line)
            if start_match:
                starts.append(float(start_match.group(1)))
            if end_match and starts:
                freeze_start = starts.pop(0)
                freeze_end = float(end_match.group(1))
                rows.append({
                    "start": round(start + freeze_start, 2),
                    "end": round(start + freeze_end, 2),
                    "duration": round(max(0.0, freeze_end - freeze_start), 2),
                })
    return rows


def window_score(window, scene_changes, black_segments, freeze_segments, transcript_segments=None):
    start = float(window["start"])
    end = float(window["end"])
    duration = max(0.1, end - start)
    change_count = sum(1 for t in scene_changes if start <= t <= end)
    black_seconds = overlap_total(start, end, black_segments)
    freeze_seconds = overlap_total(start, end, freeze_segments)
    speech_chars = 0
    for row in transcript_segments or []:
        try:
            row_start = float(row.get("start", 0))
            row_end = float(row.get("end", row_start))
        except Exception:
            continue
        if row_start < end and row_end > start:
            speech_chars += len(str(row.get("text", "")))
    score = 45
    score += min(25, change_count * 4)
    score += min(15, speech_chars // 12)
    score -= min(35, int((black_seconds / duration) * 50))
    score -= min(25, int((freeze_seconds / duration) * 35))
    if duration < 4:
        score -= 10
    return max(0, min(100, int(score)))


def overlap_total(start, end, rows):
    total = 0.0
    for row in rows or []:
        try:
            row_start = float(row.get("start", 0))
            row_end = float(row.get("end", row_start))
        except Exception:
            continue
        overlap = max(0.0, min(end, row_end) - max(start, row_start))
        total += overlap
    return total


def candidate_windows(spans, scene_changes, black_segments, freeze_segments, transcript_segments=None):
    candidates = []
    base_lengths = [6, 10, 15]
    anchors = []
    for span in spans:
        anchors.append(float(span["start"]))
    anchors.extend(scene_changes)
    for row in transcript_segments or []:
        text = str(row.get("text", "")).strip()
        if len(text) >= 8:
            try:
                anchors.append(float(row.get("start", 0)))
            except Exception:
                pass
    for anchor in sorted(set(round(a, 2) for a in anchors)):
        containing = next((span for span in spans if float(span["start"]) <= anchor <= float(span["end"])), None)
        if not containing:
            continue
        span_start = float(containing["start"])
        span_end = float(containing["end"])
        for length in base_lengths:
            start = clamp(anchor - 1.0, span_start, span_end)
            end = clamp(start + length, span_start, span_end)
            if end - start < 4:
                continue
            item = {
                "start": round(start, 2),
                "end": round(end, 2),
                "duration": round(end - start, 2),
            }
            item["score"] = window_score(item, scene_changes, black_segments, freeze_segments, transcript_segments)
            item["scene_change_count"] = sum(1 for t in scene_changes if item["start"] <= t <= item["end"])
            item["black_seconds"] = round(overlap_total(item["start"], item["end"], black_segments), 2)
            item["freeze_seconds"] = round(overlap_total(item["start"], item["end"], freeze_segments), 2)
            item["reason"] = explain_candidate(item)
            candidates.append(item)
    candidates.sort(key=lambda row: (row["score"], row["scene_change_count"], row["duration"]), reverse=True)
    selected = []
    for item in candidates:
        if any(max(0.0, min(item["end"], x["end"]) - max(item["start"], x["start"])) >= min(item["duration"], x["duration"]) * 0.55 for x in selected):
            continue
        selected.append(item)
        if len(selected) >= 24:
            break
    selected.sort(key=lambda row: row["start"])
    return selected


def explain_candidate(item):
    parts = []
    if item.get("scene_change_count", 0) >= 2:
        parts.append("画面变化较多")
    if item.get("black_seconds", 0) > 0.5:
        parts.append("含黑场，需谨慎")
    if item.get("freeze_seconds", 0) > 0.8:
        parts.append("含静止画面，需谨慎")
    if not parts:
        parts.append("可作为普通候选片段")
    return "，".join(parts)


def build_visual_verdict(media_info, spans, scene_changes, candidates, black_segments, freeze_segments):
    duration = span_total(spans)
    if duration <= 0:
        return {
            "level": "reject",
            "score": 0,
            "reason": "没有可扫描片段。",
        }
    width = int(media_info.get("width") or 0)
    height = int(media_info.get("height") or 0)
    score = 60
    if width < 720 or height < 720:
        score -= 8
    if width < 540 or height < 540:
        score -= 4
    if not candidates:
        score -= 30
    elif len(candidates) >= 8:
        score += 8
    elif len(candidates) >= 4:
        score += 4
    if len(scene_changes) / max(1, duration / 60) < 2:
        score -= 10
    bad_seconds = overlap_total(spans[0]["start"], spans[-1]["end"], black_segments) + overlap_total(spans[0]["start"], spans[-1]["end"], freeze_segments)
    if bad_seconds / max(1, duration) > 0.2:
        score -= 20
    score = max(0, min(100, int(score)))
    if score >= 68:
        level = "usable"
    elif score >= 38:
        level = "limited"
    else:
        level = "reject"
    reasons = []
    if width < 720 or height < 720:
        reasons.append(f"源分辨率 {width}x{height} 偏低")
    if candidates:
        reasons.append(f"找到 {len(candidates)} 个候选片段")
    else:
        reasons.append("没有找到足够候选片段")
    reasons.append(f"场景变化点 {len(scene_changes)} 个")
    reasons.append(f"扫描窗口 {len(spans)} 段")
    return {
        "level": level,
        "score": score,
        "reason": "；".join(reasons),
    }


def scan_video(video, outdir, spans=None, max_scan_seconds=240, sample_every=2.0, max_frames=80, title="", quick=False):
    video = Path(video)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    probe = analyzer.ffprobe_json(str(video))
    media_info = analyzer.extract_media_info(probe, str(video))
    duration = float(media_info.get("duration_seconds") or 0)
    scan_spans = normalize_spans(spans, duration) if spans else default_scan_spans(duration, max_seconds=max_scan_seconds)
    frames_dir = outdir / "frames"
    frame_rows = extract_sample_frames(video, scan_spans, frames_dir, sample_every=sample_every, max_frames=max_frames)
    contact_sheet = make_contact_sheet(frame_rows, outdir / "contact_sheet.jpg")
    if quick:
        scene_changes = [row["time"] for row in frame_rows if row.get("ok")]
        black_segments = []
        freeze_segments = []
    else:
        scene_changes = detect_scene_changes(video, scan_spans)
        black_segments = detect_black_segments(video, scan_spans)
        freeze_segments = detect_freeze_segments(video, scan_spans)
    transcript_segments = []
    report = {
        "title": title or video.stem,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "video": str(video),
        "media_info": media_info,
        "scan_spans": scan_spans,
        "sample_frames": frame_rows,
        "contact_sheet": contact_sheet,
        "scene_changes": scene_changes,
        "black_segments": black_segments,
        "freeze_segments": freeze_segments,
        "candidate_windows": candidate_windows(scan_spans, scene_changes, black_segments, freeze_segments, transcript_segments),
    }
    report["visual_verdict"] = build_visual_verdict(
        media_info,
        scan_spans,
        scene_changes,
        report["candidate_windows"],
        black_segments,
        freeze_segments,
    )
    json_path = outdir / "visual_scan.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = outdir / "visual_scan.md"
    md_path.write_text(to_markdown(report), encoding="utf-8")
    return report


def to_markdown(report):
    verdict = report.get("visual_verdict", {})
    lines = [
        f"# {report.get('title', '视觉扫描')}",
        "",
        f"- 视觉评级：{verdict.get('level')} / {verdict.get('score')}",
        f"- 原因：{verdict.get('reason')}",
        f"- 抽帧证据图：{report.get('contact_sheet') or '未生成'}",
        f"- 场景变化点：{len(report.get('scene_changes', []))}",
        f"- 黑场片段：{len(report.get('black_segments', []))}",
        f"- 静止片段：{len(report.get('freeze_segments', []))}",
        "",
        "## 候选片段",
    ]
    for item in report.get("candidate_windows", [])[:12]:
        lines.append(
            f"- {seconds_label(item.get('start'))}-{seconds_label(item.get('end'))} "
            f"score={item.get('score')}：{item.get('reason')}"
        )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="视频视觉扫描：抽帧、场景变化、黑场/静止、候选片段")
    parser.add_argument("video")
    parser.add_argument("--outdir", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--max-scan-seconds", type=float, default=240)
    parser.add_argument("--sample-every", type=float, default=2.0)
    parser.add_argument("--max-frames", type=int, default=80)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()

    video = Path(args.video)
    if not video.exists():
        raise SystemExit(f"video not found: {video}")
    outdir = Path(args.outdir) if args.outdir else DEFAULT_RUNS_DIR / f"visual-scan-{safe_slug(video.stem)}"
    report = scan_video(
        video,
        outdir,
        max_scan_seconds=args.max_scan_seconds,
        sample_every=args.sample_every,
        max_frames=args.max_frames,
        quick=args.quick,
        title=args.title or video.stem,
    )
    print(json.dumps({
        "ok": True,
        "outdir": str(outdir),
        "json": str(Path(outdir) / "visual_scan.json"),
        "report": str(Path(outdir) / "visual_scan.md"),
        "contact_sheet": report.get("contact_sheet", ""),
        "visual_verdict": report.get("visual_verdict", {}),
        "candidate_count": len(report.get("candidate_windows", [])),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
