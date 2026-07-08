import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
VIRAL_FACTORY = SCRIPT_DIR / "viral_factory.py"
DEFAULT_RUNS_DIR = SCRIPT_DIR / "runs"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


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
    return text.strip("-")[:80] or "batch"


def find_videos(folder, recursive=False):
    folder = Path(folder)
    iterator = folder.rglob("*") if recursive else folder.glob("*")
    videos = []
    for path in iterator:
        if path.is_file() and path.suffix.lower() in VIDEO_EXTS:
            videos.append(path)
    return sorted(videos, key=lambda p: p.name.lower())


def parse_factory_stdout(stdout):
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    for index in range(len(lines)):
        candidate = "\n".join(lines[index:])
        if candidate.startswith("{"):
            try:
                return json.loads(candidate)
            except Exception:
                continue
    return {}


def read_manifest(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def main():
    parser = argparse.ArgumentParser(description="批量全能爆款候选成片机")
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--outdir", default="")
    parser.add_argument("--example-video", default="")
    parser.add_argument("--recursive", action="store_true")
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--fast", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--reuse-analysis", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--max-variants", type=int, default=3)
    parser.add_argument("--min-viral-score", type=int, default=62)
    parser.add_argument("--skip-visual-scan", action="store_true")
    parser.add_argument("--max-scan-seconds", type=float, default=180)
    args = parser.parse_args()

    input_dir = Path(args.input_dir)
    if not input_dir.exists():
        raise SystemExit(f"input dir not found: {input_dir}")
    outdir = Path(args.outdir) if args.outdir else DEFAULT_RUNS_DIR / f"viral-batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    outdir.mkdir(parents=True, exist_ok=True)

    videos = find_videos(input_dir, recursive=args.recursive)
    if args.limit and args.limit > 0:
        videos = videos[:args.limit]

    rows = []
    for index, video in enumerate(videos, 1):
        item_outdir = outdir / f"{index:03d}-{safe_slug(video.stem)}"
        cmd = [
            sys.executable,
            VIRAL_FACTORY,
            "--material-video",
            video,
            "--outdir",
            item_outdir,
            "--title",
            video.stem,
            "--max-variants",
            str(args.max_variants),
            "--min-viral-score",
            str(args.min_viral_score),
            "--max-scan-seconds",
            str(args.max_scan_seconds),
        ]
        if args.example_video:
            cmd.extend(["--example-video", args.example_video])
        if args.render:
            cmd.append("--render")
        if args.fast:
            cmd.append("--fast")
        if args.no_llm:
            cmd.append("--no-llm")
        if args.reuse_analysis:
            cmd.append("--reuse-analysis")
        if args.skip_visual_scan:
            cmd.append("--skip-visual-scan")
        stdout, stderr, code = run(cmd, check=False)
        parsed = parse_factory_stdout(stdout)
        manifest = read_manifest(parsed.get("manifest", item_outdir / "viral_factory_manifest.json"))
        director = manifest.get("director_plan", {})
        visual = manifest.get("material_visual_scan", {}) or {}
        rendered = manifest.get("rendered_variants", [])
        post_pass = sum(1 for item in rendered if (item.get("post_review") or {}).get("verdict") == "pass")
        post_limited = sum(1 for item in rendered if (item.get("post_review") or {}).get("verdict") == "limited")
        post_reject = sum(1 for item in rendered if (item.get("post_review") or {}).get("verdict") == "reject")
        errors = [c for c in manifest.get("quality_checks", []) if c.get("level") == "error"]
        warnings = [c for c in manifest.get("quality_checks", []) if c.get("level") == "warning"]
        rows.append({
            "index": index,
            "video": str(video),
            "outdir": str(item_outdir),
            "ok": code == 0,
            "route": director.get("route"),
            "route_label": director.get("route_label"),
            "verdict": director.get("material_verdict"),
            "visual_score": (visual.get("visual_verdict") or {}).get("score"),
            "rendered_count": len(rendered),
            "post_pass": post_pass,
            "post_limited": post_limited,
            "post_reject": post_reject,
            "errors": len(errors),
            "warnings": len(warnings),
            "stdout_tail": (stdout or "")[-1200:],
            "stderr_tail": (stderr or "")[-1200:],
        })

    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "input_dir": str(input_dir),
        "outdir": str(outdir),
        "render_requested": bool(args.render),
        "count": len(rows),
        "rows": rows,
    }
    summary_path = outdir / "batch_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = outdir / "batch_summary.md"
    lines = [
        "# 批量全能爆款候选机报告",
        "",
        f"- 输入目录：{input_dir}",
        f"- 数量：{len(rows)}",
        f"- 渲染：{bool(args.render)}",
        "",
        "| # | 素材 | 路线 | 结论 | 视觉分 | 成片 | 错误 | 警告 |",
        "|---|---|---|---|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f"| {row['index']} | {Path(row['video']).name} | {row.get('route_label') or ''} | "
            f"{row.get('verdict') or ''} | {row.get('visual_score') or ''} | "
            f"{row.get('rendered_count')} "
            f"(过{row.get('post_pass')}/限{row.get('post_limited')}/拒{row.get('post_reject')}) | "
            f"{row.get('errors')} | {row.get('warnings')} |"
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "outdir": str(outdir),
        "summary": str(summary_path),
        "report": str(md_path),
        "count": len(rows),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
