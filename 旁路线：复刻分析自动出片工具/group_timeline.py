import argparse
import json
from datetime import datetime
from pathlib import Path


def build_timeline(group_summary):
    groups = group_summary.get("groups", [])
    timeline = []
    for item in groups:
        analysis = item.get("analysis", {}) or {}
        timeline.append({
            "group_index": item.get("group_index"),
            "start_second": item.get("start_second"),
            "end_second": item.get("end_second"),
            "start_human": item.get("start_human"),
            "end_human": item.get("end_human"),
            "scene_type": analysis.get("scene_type", ""),
            "group_summary": analysis.get("group_summary", ""),
            "continuity_note": analysis.get("continuity_note", ""),
            "visual_hook_score": analysis.get("visual_hook_score"),
            "motion_score": analysis.get("motion_score"),
            "clarity_score": analysis.get("clarity_score"),
            "interesting_moments": analysis.get("interesting_moments", []),
            "risks": analysis.get("risks", []),
        })
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "video": group_summary.get("video"),
        "video_role": group_summary.get("video_role"),
        "fps": group_summary.get("fps"),
        "analysis_mode": group_summary.get("analysis_mode"),
        "frame_send_mode": group_summary.get("frame_send_mode"),
        "group_size": group_summary.get("group_size"),
        "selected_start_group": group_summary.get("selected_start_group", 0),
        "selected_end_group": group_summary.get("selected_end_group", 0),
        "selected_group_count": group_summary.get("selected_group_count", len(groups)),
        "selected_frame_count": group_summary.get("selected_frame_count", 0),
        "failed_group_count": group_summary.get("failed_group_count", 0),
        "failed_group_indices": group_summary.get("failed_group_indices", []),
        "timeline": timeline,
    }


def main():
    parser = argparse.ArgumentParser(description="组级视觉分析汇总成时间轴")
    parser.add_argument("--group-summary-json", required=True)
    parser.add_argument("--out-json", required=True)
    args = parser.parse_args()
    obj = json.loads(Path(args.group_summary_json).read_text(encoding="utf-8"))
    timeline = build_timeline(obj)
    out = Path(args.out_json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "out_json": str(out), "timeline_count": len(timeline.get("timeline", []))}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
