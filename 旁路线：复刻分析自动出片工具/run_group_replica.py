import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
FRAME_CACHE_SCRIPT = SCRIPT_DIR / "frame_cache.py"
GROUP_VISION_SCRIPT = SCRIPT_DIR / "group_vision_llm.py"
GROUP_TIMELINE_SCRIPT = SCRIPT_DIR / "group_timeline.py"
GROUP_ALIGN_SCRIPT = SCRIPT_DIR / "group_align_llm.py"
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


def run_python(script, *args):
    return run([sys.executable, script, *args])


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_json_from_stdout(stdout_text):
    text = (stdout_text or "").strip()
    if not text:
        return {}
    return json.loads(text)


def build_frame_cache_args(video, outdir, fps, max_width, group_size, force_rebuild):
    args = [
        video,
        "--outdir", outdir,
        "--fps", str(fps),
        "--max-width", str(max_width),
        "--group-size", str(group_size),
    ]
    if force_rebuild:
        args.append("--force-rebuild")
    return args


def extend_group_selection_args(base_args, start_group, end_group, limit_groups, resume_json):
    args = list(base_args)
    if start_group and start_group > 0:
        args += ["--start-group", str(start_group)]
    if end_group and end_group > 0:
        args += ["--end-group", str(end_group)]
    if limit_groups and limit_groups > 0:
        args += ["--limit-groups", str(limit_groups)]
    if resume_json:
        args += ["--resume-from-json", str(resume_json)]
    return args


def main():
    parser = argparse.ArgumentParser(description="双视频逐组大模型复刻主入口")
    parser.add_argument("--example-video", required=True)
    parser.add_argument("--material-video", required=True)
    parser.add_argument("--outdir", required=True)
    parser.add_argument("--group-size", type=int, default=DEFAULT_PRECISION_GROUP_SIZE)
    parser.add_argument("--fps", type=float, default=1.0)
    parser.add_argument("--max-width", type=int, default=640)
    parser.add_argument("--limit-example-groups", type=int, default=0)
    parser.add_argument("--limit-material-groups", type=int, default=0)
    parser.add_argument("--start-example-group", type=int, default=0)
    parser.add_argument("--end-example-group", type=int, default=0)
    parser.add_argument("--start-material-group", type=int, default=0)
    parser.add_argument("--end-material-group", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--force-rebuild-cache", action="store_true")
    args = parser.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    example_cache_dir = outdir / "example_frame_cache"
    material_cache_dir = outdir / "material_frame_cache"

    example_cache_stdout, _, _ = run_python(
        FRAME_CACHE_SCRIPT,
        *build_frame_cache_args(
            args.example_video,
            example_cache_dir,
            args.fps,
            args.max_width,
            args.group_size,
            args.force_rebuild_cache,
        ),
    )
    material_cache_stdout, _, _ = run_python(
        FRAME_CACHE_SCRIPT,
        *build_frame_cache_args(
            args.material_video,
            material_cache_dir,
            args.fps,
            args.max_width,
            args.group_size,
            args.force_rebuild_cache,
        ),
    )

    example_manifest = example_cache_dir / "frame_cache_manifest.json"
    material_manifest = material_cache_dir / "frame_cache_manifest.json"

    example_groups_json = outdir / "example_group_vision.json"
    material_groups_json = outdir / "material_group_vision.json"

    example_args = [
        "--frame-cache-manifest", example_manifest,
        "--out-json", example_groups_json,
        "--video-role", "example",
    ]
    material_args = [
        "--frame-cache-manifest", material_manifest,
        "--out-json", material_groups_json,
        "--video-role", "material",
    ]
    example_args = extend_group_selection_args(
        example_args,
        args.start_example_group,
        args.end_example_group,
        args.limit_example_groups,
        example_groups_json if args.resume else "",
    )
    material_args = extend_group_selection_args(
        material_args,
        args.start_material_group,
        args.end_material_group,
        args.limit_material_groups,
        material_groups_json if args.resume else "",
    )

    run_python(GROUP_VISION_SCRIPT, *example_args)
    run_python(GROUP_VISION_SCRIPT, *material_args)

    example_timeline = outdir / "example_group_timeline.json"
    material_timeline = outdir / "material_group_timeline.json"
    run_python(GROUP_TIMELINE_SCRIPT, "--group-summary-json", example_groups_json, "--out-json", example_timeline)
    run_python(GROUP_TIMELINE_SCRIPT, "--group-summary-json", material_groups_json, "--out-json", material_timeline)

    alignment_json = outdir / "group_alignment.json"
    run_python(GROUP_ALIGN_SCRIPT, "--example-timeline-json", example_timeline, "--material-timeline-json", material_timeline, "--out-json", alignment_json)

    example_manifest_obj = load_json(example_manifest)
    material_manifest_obj = load_json(material_manifest)
    example_cache_result = load_json_from_stdout(example_cache_stdout)
    material_cache_result = load_json_from_stdout(material_cache_stdout)
    example_groups_obj = load_json(example_groups_json)
    material_groups_obj = load_json(material_groups_json)

    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "example_video": args.example_video,
        "material_video": args.material_video,
        "fps": args.fps,
        "group_size": args.group_size,
        "resume": bool(args.resume),
        "force_rebuild_cache": bool(args.force_rebuild_cache),
        "start_example_group": args.start_example_group,
        "end_example_group": args.end_example_group,
        "start_material_group": args.start_material_group,
        "end_material_group": args.end_material_group,
        "example_manifest": str(example_manifest),
        "material_manifest": str(material_manifest),
        "example_cache_reused": bool(example_cache_result.get("reused_existing")),
        "material_cache_reused": bool(material_cache_result.get("reused_existing")),
        "example_total_groups": example_manifest_obj.get("group_count"),
        "material_total_groups": material_manifest_obj.get("group_count"),
        "example_groups_json": str(example_groups_json),
        "material_groups_json": str(material_groups_json),
        "example_groups_done": example_groups_obj.get("group_count"),
        "material_groups_done": material_groups_obj.get("group_count"),
        "example_groups_reused": example_groups_obj.get("reused_group_count"),
        "material_groups_reused": material_groups_obj.get("reused_group_count"),
        "example_groups_failed": example_groups_obj.get("failed_group_count"),
        "material_groups_failed": material_groups_obj.get("failed_group_count"),
        "example_timeline_json": str(example_timeline),
        "material_timeline_json": str(material_timeline),
        "alignment_json": str(alignment_json),
    }
    (outdir / "group_replica_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "outdir": str(outdir),
        "alignment_json": str(alignment_json),
        "example_cache_reused": summary["example_cache_reused"],
        "material_cache_reused": summary["material_cache_reused"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
