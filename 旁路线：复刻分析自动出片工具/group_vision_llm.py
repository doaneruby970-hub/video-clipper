import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ENV_PATH = SCRIPT_DIR / ".env"
DEFAULT_LLM_LOCK_PATH = SCRIPT_DIR / "runs" / ".replica_llm_single_task.lock"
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


def load_dotenv(path):
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def acquire_llm_lock():
    lock_path = Path(os.getenv("REPLICA_LLM_LOCK_PATH", str(DEFAULT_LLM_LOCK_PATH)))
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    wait_seconds = int(os.getenv("REPLICA_LLM_LOCK_WAIT_SECONDS", "1800"))
    stale_seconds = int(os.getenv("REPLICA_LLM_LOCK_STALE_SECONDS", "3600"))
    started = time.time()
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "pid": os.getpid(),
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                    "note": "LLM single-task lock for group_vision_llm",
                }, ensure_ascii=False))
            return lock_path
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > stale_seconds:
                    lock_path.unlink(missing_ok=True)
                    continue
            except Exception:
                pass
            if time.time() - started > wait_seconds:
                raise TimeoutError(f"LLM is busy too long, lock still exists: {lock_path}")
            time.sleep(2)


def release_llm_lock(lock_path):
    try:
        Path(lock_path).unlink(missing_ok=True)
    except Exception:
        pass


def image_to_data_url(path):
    ext = Path(path).suffix.lower()
    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
    data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return f"data:{mime};base64,{data}"


def build_messages(group, video_role="material"):
    frames = group.get("frames", [])
    precision_mode = len(frames) <= DEFAULT_PRECISION_GROUP_SIZE
    content = []
    content.append({
        "type": "text",
        "text": (
            f"这是 {video_role} 视频的一个连续时间组。"
            f"组号 {group.get('group_index')}，时间范围 {group.get('start_human')} 到 {group.get('end_human')}，"
            f"共 {len(frames)} 帧。请严格按时间顺序看图。"
        )
    })
    for frame in frames:
        content.append({
            "type": "text",
            "text": f"时间 {frame.get('time_human')}（第 {int(frame.get('second', 0))} 秒）"
        })
        content.append({
            "type": "image_url",
            "image_url": {"url": image_to_data_url(frame["path"])}
        })
    if precision_mode:
        content.append({
            "type": "text",
            "text": (
                "Precision mode: inspect each frame closely. Track exact level labels, success or failure, "
                "rebuild or upgrade steps, on-screen text, and the real order of events. "
                "Do not merge nearby stages into one summary."
            )
        })
    return content


def call_llm_group(group, video_role="material"):
    api_key = os.getenv("REPLICA_LLM_API_KEY", "").strip()
    base_url = os.getenv("REPLICA_LLM_BASE_URL", "").strip().rstrip("/")
    model = os.getenv("REPLICA_LLM_MODEL", "").strip()
    if not (api_key and base_url and model):
        return {"enabled": False, "used": False, "reason": "missing_llm_config"}

    system = (
        "你是视频视觉分析助手。你会按时间顺序看一组连续视频帧。"
        "必须只返回 JSON。不要幻想听到了音频，不要补不存在的画面。"
    )
    user_schema = {
        "group_summary": "简明中文摘要",
        "key_objects": ["出现的主体对象"],
        "actions": ["发生了什么动作"],
        "scene_type": "如开场/铺垫/冲突/转场/高潮/收尾/普通",
        "visual_hook_score": "0-100",
        "motion_score": "0-100",
        "clarity_score": "0-100",
        "interesting_moments": [
            {"second": 0, "reason": "为什么值得注意"}
        ],
        "continuity_note": "这30秒整体在讲什么",
        "risks": ["可能的问题，比如重复、无聊、看不清"],
    }
    body = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": build_messages(group, video_role=video_role) + [
                {"type": "text", "text": f"请返回 JSON，结构为：{json.dumps(user_schema, ensure_ascii=False)}"}
            ]},
        ],
    }
    req = urllib.request.Request(
        base_url + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
        method="POST",
    )
    lock = None
    try:
        lock = acquire_llm_lock()
        with urllib.request.urlopen(req, timeout=600) as resp:
            raw = resp.read().decode("utf-8", "ignore")
        obj = json.loads(raw)
        content = obj["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content)
        start = content.find("{")
        end = content.rfind("}")
        if start >= 0 and end > start:
            content = content[start:end + 1]
        return {
            "enabled": True,
            "used": True,
            "model": model,
            "base_url": base_url,
            "result": json.loads(content),
        }
    except Exception as exc:
        return {
            "enabled": True,
            "used": False,
            "model": model,
            "base_url": base_url,
            "reason": str(exc),
        }
    finally:
        if lock:
            release_llm_lock(lock)


def select_groups(groups, start_group=0, end_group=0, limit_groups=0):
    selected = list(groups or [])
    if start_group and start_group > 0:
        selected = [group for group in selected if int(group.get("group_index", 0)) >= int(start_group)]
    if end_group and end_group > 0:
        selected = [group for group in selected if int(group.get("group_index", 0)) <= int(end_group)]
    if limit_groups and limit_groups > 0:
        selected = selected[:limit_groups]
    return selected


def summarize_groups(manifest, video_role="material", limit_groups=0, resume_from_json="", start_group=0, end_group=0):
    groups = select_groups(
        manifest.get("groups", []),
        start_group=start_group,
        end_group=end_group,
        limit_groups=limit_groups,
    )
    existing_rows = []
    done_indices = set()
    if resume_from_json:
        resume_path = Path(resume_from_json)
        if resume_path.exists():
            try:
                old = json.loads(resume_path.read_text(encoding="utf-8"))
                existing_rows = old.get("groups", [])
                done_indices = {int(row.get("group_index")) for row in existing_rows if row.get("analysis")}
            except Exception:
                existing_rows = []
                done_indices = set()
    selected_indices = {int(group.get("group_index", 0)) for group in groups}
    result_rows = {}
    for row in existing_rows:
        try:
            idx = int(row.get("group_index", 0))
        except Exception:
            continue
        result_rows[idx] = row
    reused = 0
    selected_failed_group_indices = []
    for group in groups:
        if int(group.get("group_index", 0)) in done_indices:
            reused_row = next((row for row in existing_rows if int(row.get("group_index", 0)) == int(group.get("group_index", 0))), None)
            if reused_row:
                result_rows[int(group.get("group_index", 0))] = reused_row
                reused += 1
                continue
        llm = call_llm_group(group, video_role=video_role)
        row = {
            "group_index": group.get("group_index"),
            "start_second": group.get("start_second"),
            "end_second": group.get("end_second"),
            "start_human": group.get("start_human"),
            "end_human": group.get("end_human"),
            "frame_count": group.get("frame_count"),
            "llm": {
                "enabled": llm.get("enabled"),
                "used": llm.get("used"),
                "model": llm.get("model"),
                "reason": llm.get("reason"),
            },
            "analysis": llm.get("result", {}) if llm.get("used") else {},
        }
        result_rows[int(group.get("group_index", 0))] = row
        if not llm.get("used"):
            selected_failed_group_indices.append(int(group.get("group_index", 0)))
    rows = [result_rows[idx] for idx in sorted(result_rows)]
    failed_group_indices = [
        int(row.get("group_index", 0))
        for row in rows
        if not (row.get("analysis") or {})
    ]
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "video": manifest.get("video"),
        "video_role": video_role,
        "fps": manifest.get("fps"),
        "group_size": manifest.get("group_size"),
        "analysis_mode": "precision_sequential_individual_images" if int(manifest.get("group_size", 0) or 0) <= DEFAULT_PRECISION_GROUP_SIZE else "sequential_individual_images",
        "frame_send_mode": "independent_images_in_order",
        "group_description": (
            "precision mode: each group sends a small batch of independent frame images to the LLM in timestamp order"
            if int(manifest.get("group_size", 0) or 0) <= DEFAULT_PRECISION_GROUP_SIZE
            else "each group sends independent frame images to the LLM in timestamp order"
        ),
        "selected_frame_count": sum(int((group or {}).get("frame_count", 0) or 0) for group in groups),
        "selected_start_group": int(start_group or 0),
        "selected_end_group": int(end_group or 0),
        "selected_group_count": len(groups),
        "group_count": len(rows),
        "reused_group_count": reused,
        "failed_group_count": len(failed_group_indices),
        "failed_group_indices": failed_group_indices,
        "selected_failed_group_count": len(selected_failed_group_indices),
        "selected_failed_group_indices": selected_failed_group_indices,
        "groups": rows,
    }


def main():
    load_dotenv(os.getenv("REPLICA_ENV_FILE", str(DEFAULT_ENV_PATH)))
    parser = argparse.ArgumentParser(description="30张独立图逐组送大模型做视觉分析")
    parser.add_argument("--frame-cache-manifest", required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--video-role", default="material")
    parser.add_argument("--limit-groups", type=int, default=0)
    parser.add_argument("--resume-from-json", default="")
    parser.add_argument("--start-group", type=int, default=0)
    parser.add_argument("--end-group", type=int, default=0)
    args = parser.parse_args()

    manifest = json.loads(Path(args.frame_cache_manifest).read_text(encoding="utf-8"))
    summary = summarize_groups(
        manifest,
        video_role=args.video_role,
        limit_groups=args.limit_groups,
        resume_from_json=args.resume_from_json,
        start_group=args.start_group,
        end_group=args.end_group,
    )
    out = Path(args.out_json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    payload = {
        "ok": True,
        "out_json": str(out),
        "group_count": summary.get("group_count"),
        "video_role": args.video_role,
        "failed_group_count": summary.get("failed_group_count"),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if summary.get("failed_group_count"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
