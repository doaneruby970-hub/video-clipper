import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import analyzer


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUNS_DIR = SCRIPT_DIR / "runs"
DEFAULT_PRECISION_GROUP_SIZE = 10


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
    return text.strip("-")[:90] or "frame-cache"


def load_reusable_manifest(manifest_path, video, fps, max_width, group_size):
    manifest_path = Path(manifest_path)
    if not manifest_path.exists():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        video_path = Path(video).resolve()
        manifest_video = Path(manifest.get("video", "")).resolve()
    except Exception:
        return None
    if video_path != manifest_video:
        return None
    if abs(float(manifest.get("fps", 0.0)) - float(fps)) > 1e-6:
        return None
    if int(manifest.get("max_width", 0)) != int(max_width):
        return None
    if int(manifest.get("group_size", 0)) != int(group_size):
        return None
    frame_count = int(manifest.get("frame_count", 0) or 0)
    groups = manifest.get("groups", []) or []
    if frame_count <= 0 or not groups:
        return None
    try:
        video_stat = video_path.stat()
    except Exception:
        return None
    if int(manifest.get("source_size_bytes", -1)) != int(video_stat.st_size):
        return None
    if abs(float(manifest.get("source_mtime", 0.0)) - float(video_stat.st_mtime)) > 1.0:
        return None
    seen = 0
    for group in groups:
        frames = group.get("frames", []) or []
        seen += len(frames)
        for frame in frames:
            if not Path(frame.get("path", "")).exists():
                return None
    if seen != frame_count:
        return None
    reusable = dict(manifest)
    reusable["reused_existing"] = True
    return reusable


def build_frame_cache(video, outdir, fps=1.0, max_width=640, group_size=DEFAULT_PRECISION_GROUP_SIZE, reuse_existing=True):
    video = Path(video)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    manifest_path = outdir / "frame_cache_manifest.json"
    if reuse_existing:
        reusable = load_reusable_manifest(manifest_path, video, fps, max_width, group_size)
        if reusable:
            return reusable

    probe = analyzer.ffprobe_json(str(video))
    info = analyzer.extract_media_info(probe, str(video))

    frames_dir = outdir / "frames_1fps"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for stale_frame in frames_dir.glob("*.jpg"):
        stale_frame.unlink(missing_ok=True)

    pattern = frames_dir / "frame_%05d.jpg"
    vf = f"fps={float(fps):g},scale='min(iw,{int(max_width)})':-2"
    _, stderr, returncode = run([
        analyzer.tool_cmd("ffmpeg"),
        "-y",
        "-i",
        str(video),
        "-vf",
        vf,
        "-q:v",
        "4",
        str(pattern),
    ], check=False)
    if returncode != 0:
        raise RuntimeError(f"ffmpeg frame extraction failed for {video}\n{stderr}")

    frame_files = sorted([p for p in frames_dir.iterdir() if p.is_file() and p.suffix.lower() == ".jpg"])
    if not frame_files:
        raise RuntimeError(f"no frames extracted for {video}")

    frames = []
    for index, path in enumerate(frame_files):
        second = round(index / max(0.001, float(fps)), 2)
        frames.append({
            "index": index + 1,
            "second": second,
            "time_human": analyzer.format_seconds(second),
            "path": str(path),
        })

    groups = []
    group_size = max(1, int(group_size))
    for start in range(0, len(frames), group_size):
        chunk = frames[start:start + group_size]
        groups.append({
            "group_index": len(groups) + 1,
            "start_second": chunk[0]["second"],
            "end_second": chunk[-1]["second"],
            "start_human": chunk[0]["time_human"],
            "end_human": chunk[-1]["time_human"],
            "frame_count": len(chunk),
            "frames": chunk,
        })

    video_stat = video.stat()
    analysis_mode = "precision_sequential_individual_images" if group_size <= DEFAULT_PRECISION_GROUP_SIZE else "sequential_individual_images"
    group_description = (
        "precision mode: frames are extracted as independent images and grouped in small batches for close visual reading"
        if group_size <= DEFAULT_PRECISION_GROUP_SIZE
        else "frames are extracted as independent images and grouped only for batching"
    )
    manifest = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "video": str(video.resolve()),
        "media_info": info,
        "fps": fps,
        "max_width": max_width,
        "frame_count": len(frames),
        "group_size": group_size,
        "group_count": len(groups),
        "analysis_mode": analysis_mode,
        "frame_send_mode": "independent_images_in_order",
        "group_description": group_description,
        "source_size_bytes": video_stat.st_size,
        "source_mtime": video_stat.st_mtime,
        "reused_existing": False,
        "frames_dir": str(frames_dir.resolve()),
        "groups": groups,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description="逐秒帧缓存与分组清单")
    parser.add_argument("video")
    parser.add_argument("--outdir", default="")
    parser.add_argument("--fps", type=float, default=1.0)
    parser.add_argument("--max-width", type=int, default=640)
    parser.add_argument("--group-size", type=int, default=DEFAULT_PRECISION_GROUP_SIZE)
    parser.add_argument("--force-rebuild", action="store_true")
    args = parser.parse_args()
    video = Path(args.video)
    if not video.exists():
        raise SystemExit(f"video not found: {video}")
    outdir = Path(args.outdir) if args.outdir else DEFAULT_RUNS_DIR / f"frame-cache-{safe_slug(video.stem)}"
    manifest = build_frame_cache(
        video,
        outdir,
        fps=args.fps,
        max_width=args.max_width,
        group_size=args.group_size,
        reuse_existing=not args.force_rebuild,
    )
    print(json.dumps({
        "ok": True,
        "outdir": str(outdir),
        "manifest": str(outdir / "frame_cache_manifest.json"),
        "frame_count": manifest["frame_count"],
        "group_count": manifest["group_count"],
        "reused_existing": bool(manifest.get("reused_existing")),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
