import argparse
import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
import urllib.request

import analyzer
import dual_render
import frame_cache
import group_align_llm
import group_timeline
import group_vision_llm
import post_review
import visual_scan


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUNS_DIR = SCRIPT_DIR / "runs"
DEFAULT_ENV_PATH = SCRIPT_DIR / ".env"
DEFAULT_LLM_LOCK_PATH = SCRIPT_DIR / "runs" / ".replica_llm_single_task.lock"
TEMPLATES_PATH = SCRIPT_DIR / "viral_templates.json"
DEFAULT_PRECISION_GROUP_SIZE = 10


ROUTES = {
    "news_commentary": {
        "label": "新闻讲解/热点解读",
        "signals": ["news", "breaking", "report", "headline", "新闻", "热点", "突发", "发布会", "财经"],
        "arc": ["结论钩子", "关键信息", "冲突原因", "影响结果", "一句总结"],
        "style": "信息密度高，少废话，先给结论，再给原因。",
    },
    "sports_highlight": {
        "label": "体育/比赛集锦",
        "signals": ["football", "soccer", "basketball", "match", "goal", "highlights", "比赛", "足球", "篮球", "进球", "集锦"],
        "arc": ["最强瞬间", "铺垫动作", "连续高光", "慢放/强调", "结果收口"],
        "style": "节奏快，强动词，像现场解说一样推动情绪。",
    },
    "mechanical_challenge": {
        "label": "挑战/机械/乐高过程",
        "signals": ["lego", "technic", "challenge", "bridge", "car", "test", "level", "乐高", "挑战", "闯关", "窄桥", "测试"],
        "arc": ["结果悬念", "规则/难度", "第一次尝试", "失败/卡点", "升级/变化", "最终结果"],
        "style": "围绕能不能成功制造悬念，失败和升级要讲清楚。",
    },
    "tutorial_knowledge": {
        "label": "教程/知识/方法",
        "signals": ["tutorial", "how to", "guide", "tips", "learn", "教程", "教学", "方法", "技巧", "知识"],
        "arc": ["痛点钩子", "目标结果", "步骤一", "步骤二", "避坑提醒", "行动建议"],
        "style": "清楚、短句、每一步都有结果感。",
    },
    "product_showcase": {
        "label": "产品/开箱/种草",
        "signals": ["review", "unboxing", "product", "test", "开箱", "测评", "产品", "种草", "体验"],
        "arc": ["痛点/卖点", "外观/第一印象", "核心功能", "使用场景", "优缺点", "适合谁"],
        "style": "强调使用场景和差异点，别只报参数。",
    },
    "game_highlight": {
        "label": "游戏高光/剧情",
        "signals": ["game", "gta", "minecraft", "fortnite", "游戏", "高光", "击杀", "通关", "gta"],
        "arc": ["离谱瞬间", "局势铺垫", "操作/冲突", "反转", "结果"],
        "style": "强情绪、强反差，文案像旁观者吐槽。",
    },
    "story_reversal": {
        "label": "剧情/反转/情绪",
        "signals": ["story", "drama", "prank", "reaction", "剧情", "反转", "整蛊", "反应"],
        "arc": ["反常开局", "人物目标", "误会/冲突", "反转", "情绪落点"],
        "style": "保留信息差，字幕别提前剧透。",
    },
    "generic_mix": {
        "label": "通用混剪/素材重组",
        "signals": [],
        "arc": ["强画面钩子", "说明主题", "连续看点", "变化升级", "结果/循环"],
        "style": "先保住清晰度和节奏，再追求花活。",
    },
}


VARIANT_TEMPLATES = [
    {
        "id": "hook_30s",
        "name": "30秒强钩子版",
        "target_duration": 30,
        "purpose": "开头极强，适合先测素材是否有传播潜力。",
    },
    {
        "id": "story_45s",
        "name": "45秒完整故事版",
        "target_duration": 45,
        "purpose": "保留起承转合，适合大多数短视频平台。",
    },
    {
        "id": "platform_60s",
        "name": "60秒平台版",
        "target_duration": 60,
        "purpose": "信息更完整，适合需要解释或铺垫的题材。",
    },
]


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


def load_dotenv(path):
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_templates():
    if TEMPLATES_PATH.exists():
        try:
            return json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def safe_slug(text):
    text = re.sub(r"[^\w\-\u4e00-\u9fff]+", "-", str(text), flags=re.UNICODE)
    return text.strip("-")[:90] or "viral-factory"


def now_stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def format_time(seconds):
    seconds = max(0, float(seconds or 0))
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def clamp(value, low, high):
    return max(low, min(high, value))


def route_score(route, text):
    score = 0
    lowered = text.lower()
    for token in route.get("signals", []):
        if token.lower() in lowered:
            score += 2 if len(token) > 2 else 1
    return score


def route_by_rules(report, title):
    media = report.get("media_info", {})
    classification = report.get("classification", {})
    transcript = report.get("audio_analysis", {}).get("speech_detection", {}).get("text", "")
    samples = json.dumps(report.get("transcript", {}).get("timeline_samples", []), ensure_ascii=False)
    text = " ".join([
        str(title or ""),
        str(media.get("filename", "")),
        str(classification.get("predicted_category", "")),
        str(report.get("content_summary", "")),
        transcript[:5000],
        samples[:3000],
    ])
    scores = {name: route_score(route, text) for name, route in ROUTES.items()}
    predicted = classification.get("predicted_category")
    if predicted == "lego_mechanical_challenge":
        scores["mechanical_challenge"] += 5
    if media.get("orientation") == "vertical":
        scores["generic_mix"] += 1
    best_name, best_score = max(scores.items(), key=lambda item: item[1])
    if best_score <= 0:
        best_name = "generic_mix"
    return {
        "route": best_name,
        "route_label": ROUTES[best_name]["label"],
        "confidence": "medium" if best_score >= 4 else "low",
        "scores": scores,
        "reason": "基于文件名、转写文本、基础分类和内容摘要做规则判断。",
    }


def call_llm_json(system, user, timeout=240):
    api_key = os.getenv("REPLICA_LLM_API_KEY", "").strip()
    base_url = os.getenv("REPLICA_LLM_BASE_URL", "").strip().rstrip("/")
    model = os.getenv("REPLICA_LLM_MODEL", "").strip()
    if not (api_key and base_url and model):
        return {"enabled": False, "used": False, "reason": "missing_llm_config"}
    body = {
        "model": model,
        "temperature": 0.25,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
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


def acquire_llm_lock():
    if os.getenv("REPLICA_LLM_LOCK_DISABLE", "").strip().lower() in ("1", "true", "yes"):
        return None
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
                    "note": "LLM single-task lock for viral_factory",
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


def compact_report(report):
    speech = report.get("audio_analysis", {}).get("speech_detection", {})
    return {
        "title": report.get("title"),
        "media_info": report.get("media_info", {}),
        "classification": report.get("classification", {}),
        "structure_confidence": report.get("structure_confidence"),
        "content_warnings": report.get("content_warnings", []),
        "content_summary": report.get("content_summary", ""),
        "hook_analysis": report.get("hook_analysis", []),
        "transcript": {
            "language": speech.get("language"),
            "char_count": speech.get("char_count"),
            "text_preview": speech.get("text_preview", ""),
            "timeline_samples": report.get("transcript", {}).get("timeline_samples", []),
            "segments_preview": speech.get("segments_preview", []),
            "tail_segments_preview": speech.get("tail_segments_preview", []),
        },
        "segments": report.get("segments", []),
    }


def compact_visual_scan(scan_report):
    if not scan_report:
        return None
    return {
        "visual_verdict": scan_report.get("visual_verdict", {}),
        "scan_spans": scan_report.get("scan_spans", []),
        "contact_sheet": scan_report.get("contact_sheet", ""),
        "scene_changes_preview": scan_report.get("scene_changes", [])[:40],
        "black_segments": scan_report.get("black_segments", [])[:20],
        "freeze_segments": scan_report.get("freeze_segments", [])[:20],
        "candidate_windows": scan_report.get("candidate_windows", [])[:18],
        "sample_frames": [
            {
                "time": row.get("time"),
                "time_label": row.get("time_label"),
                "path": row.get("path"),
            }
            for row in scan_report.get("sample_frames", [])[:24]
            if row.get("ok")
        ],
    }


def compact_frame_cache(cache_manifest, max_groups=8):
    if not cache_manifest:
        return None
    return {
        "analysis_mode": cache_manifest.get("analysis_mode"),
        "frame_send_mode": cache_manifest.get("frame_send_mode"),
        "fps": cache_manifest.get("fps"),
        "frame_count": cache_manifest.get("frame_count"),
        "group_size": cache_manifest.get("group_size"),
        "group_count": cache_manifest.get("group_count"),
        "frames_dir": cache_manifest.get("frames_dir"),
        "groups_preview": [
            {
                "group_index": group.get("group_index"),
                "start_second": group.get("start_second"),
                "end_second": group.get("end_second"),
                "frame_count": group.get("frame_count"),
                "frames": group.get("frames", []),
            }
            for group in (cache_manifest.get("groups") or [])[:max_groups]
        ],
    }


def compact_group_summary(group_summary, max_groups=8):
    if not group_summary:
        return None
    return {
        "video": group_summary.get("video"),
        "video_role": group_summary.get("video_role"),
        "analysis_mode": group_summary.get("analysis_mode"),
        "frame_send_mode": group_summary.get("frame_send_mode"),
        "group_size": group_summary.get("group_size"),
        "group_count": group_summary.get("group_count"),
        "selected_group_count": group_summary.get("selected_group_count"),
        "selected_frame_count": group_summary.get("selected_frame_count"),
        "reused_group_count": group_summary.get("reused_group_count"),
        "failed_group_count": group_summary.get("failed_group_count"),
        "failed_group_indices": group_summary.get("failed_group_indices", []),
        "groups_preview": [
            {
                "group_index": row.get("group_index"),
                "start_second": row.get("start_second"),
                "end_second": row.get("end_second"),
                "frame_count": row.get("frame_count"),
                "analysis": row.get("analysis", {}),
            }
            for row in (group_summary.get("groups") or [])[:max_groups]
        ],
    }


def compact_timeline(timeline_obj, max_rows=8):
    if not timeline_obj:
        return None
    return {
        "video": timeline_obj.get("video"),
        "video_role": timeline_obj.get("video_role"),
        "analysis_mode": timeline_obj.get("analysis_mode"),
        "frame_send_mode": timeline_obj.get("frame_send_mode"),
        "group_size": timeline_obj.get("group_size"),
        "selected_group_count": timeline_obj.get("selected_group_count"),
        "selected_frame_count": timeline_obj.get("selected_frame_count"),
        "failed_group_count": timeline_obj.get("failed_group_count"),
        "timeline_preview": (timeline_obj.get("timeline") or [])[:max_rows],
    }


def compact_group_alignment(alignment_obj):
    if not alignment_obj:
        return None
    result = alignment_obj.get("alignment_result", {}) or {}
    return {
        "llm": alignment_obj.get("llm", {}),
        "overall_judgement": result.get("overall_judgement", ""),
        "match_score": result.get("match_score"),
        "usable_material_spans": result.get("usable_material_spans", []),
        "excluded_material_spans": result.get("excluded_material_spans", []),
        "edit_plan_30s": result.get("edit_plan_30s", []),
        "edit_plan_45s": result.get("edit_plan_45s", []),
        "edit_plan_60s": result.get("edit_plan_60s", []),
        "voiceover_script_cn": result.get("voiceover_script_cn", []),
        "risks": result.get("risks", []),
        "alignment": result.get("alignment", []),
    }


def spans_from_group_alignment(group_alignment):
    result = (group_alignment or {}).get("alignment_result", {}) or {}
    usable = [
        {
            "start": item.get("start_second"),
            "end": item.get("end_second"),
            "reason": item.get("reason", ""),
        }
        for item in result.get("usable_material_spans", []) or []
    ]
    excluded = [
        {
            "start": item.get("start_second"),
            "end": item.get("end_second"),
            "reason": item.get("reason", ""),
        }
        for item in result.get("excluded_material_spans", []) or []
    ]
    return usable, excluded


def load_group_timeline_index(timeline_json_path):
    path = Path(str(timeline_json_path or "")).expanduser()
    if not path.exists():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    rows = obj.get("timeline", []) or []
    index = {}
    for row in rows:
        try:
            group_index = int(row.get("group_index", 0))
        except Exception:
            continue
        if group_index > 0:
            index[group_index] = row
    return index


def parse_edit_plan_group_entries(plan_lines):
    entries = []
    seen = set()
    slot_order = ["hook", "setup", "conflict", "escalation", "payoff", "ending"]
    for line in plan_lines or []:
        text = str(line or "")
        if not text.strip():
            continue
        group_match = re.search(r"group\s*(\d+)(?:\s*-\s*(\d+))?", text, flags=re.IGNORECASE)
        if not group_match:
            continue
        start_group = int(group_match.group(1))
        end_group = int(group_match.group(2) or start_group)
        if end_group < start_group:
            start_group, end_group = end_group, start_group
        group_indices = list(range(start_group, end_group + 1))
        slot = ""
        lowered = text.lower()
        for item in slot_order:
            if item in lowered:
                slot = item
                break
        key = (tuple(group_indices), slot, text.strip())
        if key in seen:
            continue
        seen.add(key)
        entries.append({
            "group_index": start_group,
            "group_indices": group_indices,
            "slot": slot,
            "reason": text.strip(),
        })
    return entries


def merge_group_rows(group_rows):
    rows = [row for row in group_rows or [] if row]
    if not rows:
        return None
    start = min(float(row.get("start_second", 0) or 0) for row in rows)
    end = max(float(row.get("end_second", 0) or 0) for row in rows)
    merged_moments = []
    merged_risks = []
    merged_summary = []
    merged_scene_types = []
    for row in rows:
        row_start = float(row.get("start_second", 0) or 0)
        for absolute in absolute_group_moments(row):
            merged_moments.append({
                "second": round(max(0.0, absolute - start), 2),
                "reason": "",
            })
        for risk in row.get("risks", []) or []:
            text = str(risk or "").strip()
            if text and text not in merged_risks:
                merged_risks.append(text)
        summary = str(row.get("group_summary") or "").strip()
        if summary:
            merged_summary.append(summary)
        scene_type = str(row.get("scene_type") or "").strip()
        if scene_type and scene_type not in merged_scene_types:
            merged_scene_types.append(scene_type)
    merged_moments.sort(key=lambda item: float(item.get("second", 0) or 0))
    return {
        "group_index": int(rows[0].get("group_index", 0) or 0),
        "group_indices": [int(row.get("group_index", 0) or 0) for row in rows],
        "start_second": round(start, 2),
        "end_second": round(end, 2),
        "start_human": rows[0].get("start_human", ""),
        "end_human": rows[-1].get("end_human", ""),
        "scene_type": " / ".join(merged_scene_types),
        "group_summary": " ".join(merged_summary),
        "interesting_moments": merged_moments,
        "risks": merged_risks,
    }


def absolute_group_moments(group_row):
    start = float(group_row.get("start_second", 0) or 0)
    end = float(group_row.get("end_second", 0) or 0)
    duration = max(0.0, end - start)
    values = []
    for item in group_row.get("interesting_moments", []) or []:
        try:
            second = float(item.get("second", 0) or 0)
        except Exception:
            continue
        if second <= duration + 1.0:
            absolute = start + second
        else:
            absolute = second
        values.append(clamp(absolute, start, end))
    return values


def normalize_reason_text(text):
    return re.sub(r"\s+", "", str(text or "").lower())


def infer_slot_from_order(index, total):
    if total <= 1:
        return "hook"
    if total == 2:
        return "hook" if index == 0 else "payoff"
    if total == 3:
        return ["hook", "conflict", "payoff"][min(index, 2)]
    if total == 4:
        return ["hook", "setup", "conflict", "escalation"][min(index, 3)]
    if total == 5:
        return ["hook", "setup", "conflict", "escalation", "payoff"][min(index, 4)]
    ordered = ["hook", "setup", "conflict"]
    tail = ["payoff", "ending"]
    if index < len(ordered):
        return ordered[index]
    if index >= total - len(tail):
        return tail[index - (total - len(tail))]
    return "escalation"


def moment_reason_score(moment_reason, target_reason, role=""):
    moment = normalize_reason_text(moment_reason)
    target = normalize_reason_text(target_reason)
    if not target:
        return 0
    score = 0
    for level in re.findall(r"level\s*\d+", target, flags=re.IGNORECASE):
        level_norm = normalize_reason_text(level)
        if level_norm and level_norm in moment:
            score += 8
    keyword_groups = [
        (["失败", "掉落", "坠落", "翻车"], 5),
        (["成功", "通过", "对勾"], 4),
        (["改装", "拆解", "拆卸", "组装", "加长"], 4),
        (["抓住", "抓", "悬挂", "摆臂"], 4),
        (["走钢丝", "平衡木", "问号"], 3),
        (["一级", "二级", "三级", "四级", "五级", "六级", "七级"], 2),
    ]
    for words, value in keyword_groups:
        if any(word in target for word in words) and any(word in moment for word in words):
            score += value
    role = str(role or "").lower()
    if role == "hook" and ("失败" in moment or "掉落" in moment):
        score += 2
    if role in {"payoff", "ending"} and ("成功" in moment or "通过" in moment or "对勾" in moment):
        score += 2
    if role in {"conflict", "escalation"} and ("失败" in moment or "改装" in moment or "问号" in moment):
        score += 2
    return score


def choose_group_focus_moment(group_row, reason="", role=""):
    start = float(group_row.get("start_second", 0) or 0)
    end = float(group_row.get("end_second", 0) or 0)
    if end <= start:
        return start
    raw_moments = group_row.get("interesting_moments", []) or []
    absolute_moments = absolute_group_moments(group_row)
    if not absolute_moments:
        return (start + end) / 2.0
    scored = []
    for idx, absolute in enumerate(absolute_moments):
        note = ""
        if idx < len(raw_moments) and isinstance(raw_moments[idx], dict):
            note = raw_moments[idx].get("reason", "")
        score = moment_reason_score(note, reason, role=role)
        scored.append((score, idx, absolute))
    scored.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    if scored and scored[0][0] > 0:
        return scored[0][2]
    return None


def choose_group_anchor(group_row, role="", reason=""):
    start = float(group_row.get("start_second", 0) or 0)
    end = float(group_row.get("end_second", 0) or 0)
    if end <= start:
        return start
    focused = choose_group_focus_moment(group_row, reason=reason, role=role)
    if focused is not None:
        return focused
    moments = absolute_group_moments(group_row)
    if not moments:
        return (start + end) / 2.0
    role = str(role or "").lower()
    if role == "hook":
        return moments[0]
    if role == "setup":
        return moments[min(len(moments) // 2, len(moments) - 1)]
    if role == "conflict":
        return moments[min(1, len(moments) - 1)]
    if role == "escalation":
        return moments[min(len(moments) // 2, len(moments) - 1)]
    if role == "ending":
        return moments[-1]
    return moments[-1]


def choose_group_window(anchor, take, start, end, role="", reason=""):
    role = str(role or "").lower()
    reason_text = normalize_reason_text(reason)
    pre_ratio = 0.5
    if role == "hook":
        pre_ratio = 0.45
    elif role == "setup":
        pre_ratio = 0.55
    elif role == "conflict":
        pre_ratio = 0.3
    elif role == "escalation":
        pre_ratio = 0.4
    elif role in {"payoff", "ending"}:
        pre_ratio = 0.6
    if "失败" in reason_text and any(word in reason_text for word in ["改装", "拆解", "拆卸", "组装", "加长"]):
        pre_ratio = 0.3
    elif any(word in reason_text for word in ["成功", "通过", "对勾"]):
        pre_ratio = max(pre_ratio, 0.58)
    elif "level" in reason_text and "失败" in reason_text:
        pre_ratio = min(pre_ratio, 0.35)
    seg_start = max(start, anchor - take * pre_ratio)
    seg_end = min(end, seg_start + take)
    if seg_end - seg_start < take:
        seg_start = max(start, seg_end - take)
    return seg_start, seg_end


def trim_group_segment(group_row, target_seconds, role="", reason=""):
    start = float(group_row.get("start_second", 0) or 0)
    end = float(group_row.get("end_second", 0) or 0)
    duration = max(0.0, end - start)
    if duration <= 0.0:
        return None
    take = clamp(float(target_seconds or 0), 2.0, duration)
    anchor = choose_group_anchor(group_row, role=role, reason=reason)
    seg_start, seg_end = choose_group_window(anchor, take, start, end, role=role, reason=reason)
    if seg_end - seg_start < 0.8:
        return None
    return {
        "start": round(seg_start, 2),
        "end": round(seg_end, 2),
        "role": role or "",
        "reason": reason or "",
        "material_group_index": int(group_row.get("group_index", 0) or 0),
    }


def build_segments_from_edit_plan(group_alignment, plan_key, target_duration):
    result = (group_alignment or {}).get("alignment_result", {}) or {}
    plan_lines = result.get(plan_key, []) or []
    entries = parse_edit_plan_group_entries(plan_lines)
    if not entries:
        return []
    alignment_rows = result.get("alignment", []) or []
    timeline_index = load_group_timeline_index((group_alignment or {}).get("material_timeline_json"))
    rows = []
    total_entries = len(entries)
    for idx, entry in enumerate(entries):
        group_indices = entry.get("group_indices") or [int(entry["group_index"])]
        group_rows = [timeline_index.get(int(group_index)) for group_index in group_indices]
        group_rows = [row for row in group_rows if row]
        if not group_rows:
            continue
        row = merge_group_rows(group_rows) if len(group_rows) > 1 else group_rows[0]
        slot = entry.get("slot", "")
        if not slot and idx < len(alignment_rows):
            slot = str(alignment_rows[idx].get("slot") or "")
        if not slot:
            slot = infer_slot_from_order(idx, total_entries)
        rows.append({
            "group_index": int(entry["group_index"]),
            "group_indices": group_indices,
            "slot": slot,
            "reason": entry.get("reason", ""),
            "row": row,
        })
    if not rows:
        return []

    weight_map = {
        "hook": 0.8,
        "setup": 1.0,
        "conflict": 1.2,
        "escalation": 1.1,
        "payoff": 1.2,
        "ending": 0.9,
    }
    weights = [weight_map.get(str(item.get("slot") or "").lower(), 1.0) for item in rows]
    weight_total = sum(weights) or 1.0
    segments = []
    previous_end = None
    for item, weight in zip(rows, weights):
        desired = max(2.5, float(target_duration) * (float(weight) / float(weight_total)))
        segment = trim_group_segment(
            item["row"],
            desired,
            role=item.get("slot", ""),
            reason=item.get("reason", ""),
        )
        if segment:
            if previous_end is not None and float(segment["start"]) < float(previous_end) - 0.6:
                duration = max(0.8, float(segment["end"]) - float(segment["start"]))
                row_start = float(item["row"].get("start_second", segment["start"]) or segment["start"])
                row_end = float(item["row"].get("end_second", segment["end"]) or segment["end"])
                shifted_start = max(row_start, float(previous_end) - 0.35)
                shifted_end = shifted_start + duration
                if shifted_end > row_end:
                    shifted_end = row_end
                    shifted_start = max(row_start, shifted_end - duration)
                if shifted_end - shifted_start >= 0.8:
                    segment["start"] = round(shifted_start, 2)
                    segment["end"] = round(shifted_end, 2)
            segments.append(segment)
            previous_end = float(segment["end"])
    return segments


def parse_voice_line_role(line):
    text = str(line or "")
    match = re.search(r"[【\[]\s*([A-Za-z]+)\s*[】\]]", text)
    if not match:
        return ""
    role = match.group(1).strip().lower()
    return role if role in {"hook", "setup", "conflict", "escalation", "payoff", "ending"} else ""


def select_variant_voice_lines(voice_lines, source_segments):
    cleaned_lines = [str(line or "") for line in voice_lines or [] if str(line or "").strip()]
    if not cleaned_lines:
        return []
    by_role = {}
    fallback = []
    for line in cleaned_lines:
        role = parse_voice_line_role(line)
        if role:
            by_role.setdefault(role, []).append(line)
        else:
            fallback.append(line)
    selected = []
    used_by_role = {}
    fallback_index = 0
    for segment in source_segments or []:
        role = str(segment.get("role") or "").lower()
        lines = by_role.get(role) or []
        used = used_by_role.get(role, 0)
        if used < len(lines):
            selected.append(lines[used])
            used_by_role[role] = used + 1
            continue
        if fallback_index < len(fallback):
            selected.append(fallback[fallback_index])
            fallback_index += 1
            continue
        if len(selected) < len(cleaned_lines):
            selected.append(cleaned_lines[len(selected)])
    return selected


def extract_level_label(text):
    raw = str(text or "")
    match = re.search(r"level\s*(\d+)", raw, flags=re.IGNORECASE)
    if match:
        return f"Level {match.group(1)}"
    match = re.search(r"第\s*([一二三四五六七八九十0-9]+)\s*关", raw)
    if match:
        return f"第{match.group(1)}关"
    return ""


def build_segment_voice_line(segment, group_row=None, fallback_index=1):
    reason = str(segment.get("reason") or "")
    summary = str((group_row or {}).get("group_summary") or "")
    combined = f"{reason} {summary}"
    level = extract_level_label(combined)
    has_fail = any(word in combined for word in ["失败", "掉落", "坠落", "翻车", "没能", "卡住"])
    has_success = any(word in combined for word in ["成功", "通过", "对勾", "通关"])
    has_rebuild = any(word in combined for word in ["拆解", "拆卸", "拆掉", "改装", "组装", "加长", "重装", "安装"])
    has_hang = any(word in combined for word in ["抓住", "木棍", "悬挂", "摆臂", "爬行", "齿轮", "传动"])
    role = str(segment.get("role") or "").lower()

    if has_fail and has_rebuild:
        if level:
            return f"{level}还是没过去，只能拆掉重做。"
        return "还是没过去，只能拆掉重做。"
    if has_fail:
        if level:
            return f"{level}一上来就失败了，小车直接掉了下去。"
        return "刚一上来就失败了，小车直接掉了下去。"
    if has_rebuild and has_success:
        if level:
            return f"重装之后，{level}终于过去了。"
        return "重装之后，这次终于过去了。"
    if has_hang and has_success:
        return "新机构终于起作用了，整车被稳稳带了过去。"
    if has_rebuild:
        return "原来的结构不够了，只能把车拆开重新组。"
    if has_success:
        if level:
            return f"{level}顺利通过，绿色对勾亮了。"
        return "这次终于通过了，绿色对勾亮了。"
    if role == "hook":
        return "刚一开局，小车就被卡住了。"
    if role == "setup":
        return "先调整结构，再试一次。"
    if role == "conflict":
        return "难度一上来，问题立刻就出现了。"
    if role == "escalation":
        return "改完还不够，后面还有更难的。"
    if role in {"payoff", "ending"}:
        return "这一段总算是稳稳过去了。"
    return f"第{fallback_index}段，继续推进测试。"


def build_variant_voice_from_selected_segments(group_alignment, source_segments):
    timeline_index = load_group_timeline_index((group_alignment or {}).get("material_timeline_json"))
    lines = []
    for idx, segment in enumerate(source_segments or [], 1):
        group_index = int(segment.get("material_group_index", 0) or 0)
        row = timeline_index.get(group_index, {})
        line = build_segment_voice_line(segment, row, fallback_index=idx)
        line = dual_render.clean_voiceover_text(line)
        if line:
            lines.append(line)
    return lines


def build_variants_from_group_alignment(group_alignment, usable_spans, route, route_info, report, templates=None):
    result = (group_alignment or {}).get("alignment_result", {}) or {}
    route_template = (templates or {}).get(route, {})
    voice_lines = result.get("voiceover_script_cn", []) or []
    if isinstance(voice_lines, str):
        voice_lines = [voice_lines]
    variants = []
    for template in VARIANT_TEMPLATES:
        target = int(template["target_duration"])
        plan_key = f"edit_plan_{target}s"
        total_available = spans_total(usable_spans)
        source_segments = []
        source_segments = build_segments_from_edit_plan(group_alignment, plan_key, target)
        if not source_segments:
            selected_spans = []
            if total_available <= target or total_available <= target + 8:
                selected_spans = [
                    {
                        "start": float(span.get("start", 0)),
                        "end": float(span.get("end", 0)),
                        "reason": str(span.get("reason", "")),
                    }
                    for span in usable_spans
                ]
            else:
                remaining = float(target)
                for span in usable_spans:
                    if remaining <= 0:
                        break
                    start = float(span.get("start", 0))
                    end = float(span.get("end", 0))
                    duration = max(0.0, end - start)
                    if duration <= 0:
                        continue
                    take_end = end if duration <= remaining else round(start + remaining, 2)
                    selected_spans.append({
                        "start": start,
                        "end": take_end,
                        "reason": str(span.get("reason", "")),
                    })
                    remaining -= max(0.0, take_end - start)
            arc = route_info.get("arc", []) or ROUTES.get(route, ROUTES["generic_mix"])["arc"]
            desired_count = 5 if target <= 32 else (6 if target <= 48 else 7)
            if selected_spans:
                durations = [max(0.0, float(span.get("end", 0)) - float(span.get("start", 0))) for span in selected_spans]
                total_duration = sum(durations) or 1.0
                counts = [max(1, int(round(desired_count * dur / total_duration))) for dur in durations]
                while sum(counts) > desired_count:
                    idx = max(range(len(counts)), key=lambda i: counts[i])
                    if counts[idx] > 1:
                        counts[idx] -= 1
                    else:
                        break
                while sum(counts) < desired_count:
                    idx = max(range(len(durations)), key=lambda i: durations[i])
                    counts[idx] += 1
                role_index = 0
                for span, subcount in zip(selected_spans, counts):
                    start = float(span.get("start", 0))
                    end = float(span.get("end", 0))
                    duration = max(0.01, end - start)
                    chunk = duration / max(1, subcount)
                    cursor = start
                    for part_idx in range(subcount):
                        seg_start = cursor
                        seg_end = end if part_idx == subcount - 1 else min(end, round(cursor + chunk, 2))
                        if seg_end - seg_start < 0.8:
                            continue
                        source_segments.append({
                            "start": round(seg_start, 2),
                            "end": round(seg_end, 2),
                            "role": arc[min(role_index, len(arc) - 1)],
                            "reason": str(span.get("reason", "")),
                        })
                        role_index += 1
                        cursor = seg_end
        if not source_segments:
            source_segments = pick_segments_from_spans(usable_spans, target, route)
        if source_segments:
            for idx, segment in enumerate(source_segments):
                if idx < len(result.get("alignment", []) or []):
                    align_row = result["alignment"][idx]
                    slot = str(align_row.get("slot") or segment.get("role") or "")
                    reason = str(align_row.get("reason") or segment.get("reason") or "")
                    segment["role"] = slot or segment.get("role")
                    segment["reason"] = reason or segment.get("reason")
        variant_voice = build_variant_voice_from_selected_segments(group_alignment, source_segments)
        if not variant_voice and voice_lines:
            variant_voice = select_variant_voice_lines(voice_lines, source_segments)
        if not variant_voice:
            variant_voice = [line for line in (result.get(plan_key, []) or []) if str(line).strip()]
        variant_voice = [dual_render.clean_voiceover_text(str(line)) for line in variant_voice if dual_render.clean_voiceover_text(str(line))]
        if not variant_voice:
            variant_voice = [make_hook_line(route, report.get("title") or report.get("media_info", {}).get("filename", ""))]
        variants.append({
            "id": template["id"],
            "name": template["name"],
            "target_duration": target,
            "purpose": template["purpose"],
            "hook": variant_voice[0] if variant_voice else make_hook_line(route, report.get("title") or ""),
            "source_segments": source_segments,
            "voiceover_script_cn": variant_voice,
            "title_ideas": build_title_ideas(route, report.get("title") or report.get("media_info", {}).get("filename", "")),
            "template_rules": {
                "must_have": route_template.get("must_have", []),
                "avoid": route_template.get("avoid", []),
                "subtitle_style": route_template.get("subtitle_style", ""),
                "audio_style": route_template.get("audio_style", ""),
            },
        })
    return variants


def build_plan_from_group_alignment(report, example_report, rule_route, group_alignment, templates=None):
    duration = float(report.get("media_info", {}).get("duration_seconds") or 0)
    route = rule_route.get("route") or "generic_mix"
    route_info = ROUTES.get(route, ROUTES["generic_mix"])
    usable_raw, excluded_raw = spans_from_group_alignment(group_alignment)
    usable = normalize_spans(usable_raw, duration)
    excluded = normalize_spans(excluded_raw, duration)
    effective_usable = effective_usable_spans(usable, excluded)
    result = (group_alignment or {}).get("alignment_result", {}) or {}
    match_score = int(result.get("match_score") or 0)
    verdict = "usable"
    if not effective_usable or match_score < 45:
        verdict = "limited"
    if not effective_usable or spans_total(effective_usable) < 10:
        verdict = "reject"
    plan = {
        "route": route,
        "route_label": route_info["label"],
        "confidence": "high" if match_score >= 75 else ("medium" if match_score >= 55 else "low"),
        "material_verdict": verdict,
        "verdict_reason": result.get("overall_judgement") or "逐秒分组对齐已完成，但仍需按素材真实质量决定是否出片。",
        "usable_spans": effective_usable,
        "excluded_spans": excluded,
        "global_style": {
            "tone": "按例子结构复刻，但不能硬编素材没有发生的内容。",
            "subtitle_style": ((templates or {}).get(route, {}) or {}).get("subtitle_style") or "每屏一到两行，短句，避免内部标签。",
            "editing_rules": [
                "优先保留逐秒分组分析确认过的关键转折。",
                "如果素材没有 payoff，就诚实停在悬念，不假装闭环。",
                "按结构对齐取段，不按平均切段硬拼。",
            ],
        },
        "variants": build_variants_from_group_alignment(group_alignment, effective_usable, route, route_info, report, templates),
        "group_alignment_summary": compact_group_alignment(group_alignment),
    }
    return plan


def ask_llm_for_director_plan(material_report, example_report, rule_route, material_visual=None, example_visual=None, templates=None):
    system = (
        "你是短视频全能总导演。你不是只做一个题材，而是先判断题材路线，"
        "再给出可执行剪辑方案。必须只返回 JSON，不要输出解释文字。"
    )
    user = {
        "goal": "把素材自动做成多版爆款候选短视频。不能保证必爆，但必须稳定、清晰、有钩子，并且差素材要敢于拒绝硬剪。",
        "allowed_routes": {
            name: {
                "label": info["label"],
                "arc": info["arc"],
                "style": info["style"],
            }
            for name, info in ROUTES.items()
        },
        "route_templates": templates or {},
        "platform_basics": {
            "aspect_ratio": "9:16",
            "resolution": "720x1280 or higher when source allows",
            "hook": "first 3 seconds must make the viewer understand why to keep watching",
            "variants": "generate meaningfully different 30s/45s/60s versions",
        },
        "rule_route_guess": rule_route,
        "material_report": compact_report(material_report),
        "material_visual_scan": compact_visual_scan(material_visual),
        "example_report": compact_report(example_report) if example_report else None,
        "example_visual_scan": compact_visual_scan(example_visual),
        "required_json_schema": {
            "route": "one allowed route key",
            "route_label": "Chinese label",
            "confidence": "high/medium/low",
            "material_verdict": "usable/limited/reject",
            "verdict_reason": "Chinese reason",
            "usable_spans": [{"start": 0, "end": 10, "reason": "why"}],
            "excluded_spans": [{"start": 0, "end": 10, "reason": "why"}],
            "global_style": {
                "tone": "Chinese voiceover tone",
                "subtitle_style": "short subtitle instruction",
                "editing_rules": ["rule"],
            },
            "variants": [
                {
                    "id": "hook_30s/story_45s/platform_60s",
                    "name": "Chinese name",
                    "target_duration": 30,
                    "hook": "first sentence",
                    "source_segments": [
                        {
                            "start": 0,
                            "end": 3,
                            "role": "hook/setup/payoff/etc",
                            "reason": "why this shot is used",
                        }
                    ],
                    "voiceover_script_cn": ["short Chinese sentence per segment"],
                    "title_ideas": ["title"],
                }
            ],
        },
    }
    return call_llm_json(system, json.dumps(user, ensure_ascii=False))


def normalize_spans(spans, duration):
    normalized = []
    for item in spans or []:
        try:
            start = float(item.get("start", 0))
            end = float(item.get("end", 0))
        except Exception:
            continue
        start = clamp(start, 0, duration)
        end = clamp(end, 0, duration)
        if end - start < 0.8:
            continue
        normalized.append({
            "start": round(start, 2),
            "end": round(end, 2),
            "reason": str(item.get("reason", "")).strip(),
        })
    normalized.sort(key=lambda item: item["start"])
    return normalized


def spans_total(spans):
    return round(sum(max(0, float(item["end"]) - float(item["start"])) for item in spans), 2)


def effective_usable_spans(usable_spans, excluded_spans):
    effective = []
    for span in usable_spans or []:
        pieces = [{"start": float(span["start"]), "end": float(span["end"]), "reason": span.get("reason", "")}]
        for exclusion in excluded_spans or []:
            next_pieces = []
            for piece in pieces:
                overlap = span_overlap(piece["start"], piece["end"], exclusion)
                if not overlap:
                    next_pieces.append(piece)
                    continue
                o_start, o_end = overlap
                if piece["start"] < o_start:
                    next_pieces.append({"start": piece["start"], "end": o_start, "reason": piece.get("reason", "")})
                if o_end < piece["end"]:
                    next_pieces.append({"start": o_end, "end": piece["end"], "reason": piece.get("reason", "")})
            pieces = next_pieces
        for piece in pieces:
            if piece["end"] - piece["start"] >= 0.8:
                effective.append({
                    "start": round(piece["start"], 2),
                    "end": round(piece["end"], 2),
                    "reason": piece.get("reason", ""),
                })
    return effective


def visual_candidate_spans(visual_report, limit=8):
    spans = []
    for item in (visual_report or {}).get("candidate_windows", [])[:limit]:
        if int(item.get("score") or 0) < 35:
            continue
        spans.append({
            "start": item.get("start"),
            "end": item.get("end"),
            "reason": f"视觉候选 score={item.get('score')}，{item.get('reason', '')}",
        })
    return spans


def default_usable_spans(report, visual_report=None):
    media = report.get("media_info", {})
    duration = float(media.get("duration_seconds") or 0)
    if duration <= 0:
        return []
    visual_spans = visual_candidate_spans(visual_report)
    if visual_spans:
        return visual_spans
    warnings = " ".join(report.get("content_warnings", []))
    if "02:17" in warnings or "2:17" in warnings:
        return [{"start": 0, "end": min(137, duration), "reason": "自动分析提示后半段可能偏题，先只使用前段主线。"}]
    if duration <= 90:
        return [{"start": 0, "end": duration, "reason": "短素材整体可用。"}]
    if duration <= 240:
        return [{"start": 0, "end": min(duration, 180), "reason": "中等长度素材先使用前半段高密度部分。"}]
    return [{"start": 0, "end": min(duration, 180), "reason": "长素材默认只取前3分钟做首轮候选，避免硬剪散段。"}]


def default_excluded_spans(report):
    media = report.get("media_info", {})
    duration = float(media.get("duration_seconds") or 0)
    warnings = " ".join(report.get("content_warnings", []))
    if duration > 137 and ("02:17" in warnings or "2:17" in warnings):
        return [{"start": 137, "end": duration, "reason": "自动分析提示这里之后可能混入偏题内容。"}]
    return []


def build_fallback_director_plan(report, example_report, rule_route, visual_report=None, templates=None):
    duration = float(report.get("media_info", {}).get("duration_seconds") or 0)
    usable = normalize_spans(default_usable_spans(report, visual_report), duration)
    excluded = normalize_spans(default_excluded_spans(report), duration)
    route = rule_route.get("route") or "generic_mix"
    route_info = ROUTES.get(route, ROUTES["generic_mix"])
    template = (templates or {}).get(route, {})
    verdict = "usable" if spans_total(usable) >= 25 else "limited"
    if spans_total(usable) < 15:
        verdict = "reject"
    plan = {
        "route": route,
        "route_label": route_info["label"],
        "confidence": rule_route.get("confidence", "low"),
        "material_verdict": verdict,
        "verdict_reason": "没有拿到稳定的大模型分镜时，先用视觉候选和保守规则生成候选；可用片段不足会拒绝出片。",
        "usable_spans": usable,
        "excluded_spans": excluded,
        "global_style": {
            "tone": "短句、强钩子、少解释，先让人想看完。",
            "subtitle_style": template.get("subtitle_style") or "每屏一到两行，避免内部标签和长句。",
            "editing_rules": [
                "只使用可用片段，不碰排除片段。",
                "前3秒必须给结果悬念或强画面。",
                "一条成片只讲一个主题。",
            ] + template.get("must_have", []),
        },
        "variants": [],
    }
    for template in VARIANT_TEMPLATES:
        plan["variants"].append(build_rule_variant(template, usable, route, route_info, report, templates))
    return plan


def run_group_replica_pipeline(
    material_report,
    example_report,
    material_frame_cache,
    example_frame_cache,
    outdir,
    fast=False,
    no_llm=False,
    reuse_analysis=False,
    group_size=30,
    limit_example_groups=0,
    limit_material_groups=0,
    start_example_group=0,
    end_example_group=0,
    start_material_group=0,
    end_material_group=0,
):
    if not material_frame_cache or not example_frame_cache or not example_report:
        return None
    if fast or no_llm:
        return None

    outdir = Path(outdir)
    material_groups_json = outdir / "material_group_vision.json"
    example_groups_json = outdir / "example_group_vision.json"
    material_timeline_json = outdir / "material_group_timeline.json"
    example_timeline_json = outdir / "example_group_timeline.json"
    alignment_json = outdir / "group_alignment.json"

    material_group_summary = None
    example_group_summary = None
    material_timeline = None
    example_timeline = None
    group_alignment = None

    material_group_summary = group_vision_llm.summarize_groups(
        material_frame_cache,
        video_role="material",
        resume_from_json=str(material_groups_json) if material_groups_json.exists() else "",
        limit_groups=limit_material_groups,
        start_group=start_material_group,
        end_group=end_material_group,
    )
    material_groups_json.write_text(json.dumps(material_group_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if material_group_summary.get("failed_group_count"):
        return None

    example_group_summary = group_vision_llm.summarize_groups(
        example_frame_cache,
        video_role="example",
        resume_from_json=str(example_groups_json) if example_groups_json.exists() else "",
        limit_groups=limit_example_groups,
        start_group=start_example_group,
        end_group=end_example_group,
    )
    example_groups_json.write_text(json.dumps(example_group_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if example_group_summary.get("failed_group_count"):
        return None

    material_timeline = group_timeline.build_timeline(material_group_summary)
    material_timeline_json.write_text(json.dumps(material_timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    example_timeline = group_timeline.build_timeline(example_group_summary)
    example_timeline_json.write_text(json.dumps(example_timeline, ensure_ascii=False, indent=2), encoding="utf-8")

    alignment_result = group_align_llm.align_timelines(example_timeline, material_timeline)
    if not alignment_result.get("used"):
        return None
    group_alignment = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "example_timeline_json": str(example_timeline_json.resolve()),
        "material_timeline_json": str(material_timeline_json.resolve()),
        "llm": {
            "enabled": alignment_result.get("enabled"),
            "used": alignment_result.get("used"),
            "model": alignment_result.get("model"),
            "base_url": alignment_result.get("base_url"),
            "reason": alignment_result.get("reason"),
        },
        "alignment_result": alignment_result.get("result", {}) if alignment_result.get("used") else {},
    }
    alignment_json.write_text(json.dumps(group_alignment, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "material_group_summary": material_group_summary,
        "example_group_summary": example_group_summary,
        "material_timeline": material_timeline,
        "example_timeline": example_timeline,
        "group_alignment": group_alignment,
        "material_groups_json": str(material_groups_json),
        "example_groups_json": str(example_groups_json),
        "material_timeline_json": str(material_timeline_json),
        "example_timeline_json": str(example_timeline_json),
        "alignment_json": str(alignment_json),
    }


def pick_segments_from_spans(usable_spans, target_duration, route):
    if not usable_spans:
        return []
    arc = ROUTES.get(route, ROUTES["generic_mix"])["arc"]
    if target_duration <= 32:
        count = 5
    elif target_duration <= 48:
        count = 6
    else:
        count = 7
    segment_duration = max(3.0, target_duration / count)
    total_available = spans_total(usable_spans)
    if total_available < target_duration:
        segment_duration = max(2.0, total_available / count)
    result = []
    cursor_span_index = 0
    cursor = usable_spans[0]["start"]
    for index in range(count):
        if cursor_span_index >= len(usable_spans):
            break
        span = usable_spans[cursor_span_index]
        if cursor + 1.0 >= span["end"]:
            cursor_span_index += 1
            if cursor_span_index >= len(usable_spans):
                break
            span = usable_spans[cursor_span_index]
            cursor = span["start"]
        end = min(span["end"], cursor + segment_duration)
        role = arc[min(index, len(arc) - 1)]
        result.append({
            "start": round(cursor, 2),
            "end": round(end, 2),
            "role": role,
            "reason": f"用于{role}",
        })
        cursor = end
    if result and result[0]["end"] - result[0]["start"] > 4:
        first = result[0]
        hook_len = min(3.0, first["end"] - first["start"])
        # The hook uses the end of the first visual span to show a stronger moment first.
        first["start"] = round(max(first["start"], first["end"] - hook_len), 2)
    return result


def build_rule_variant(template, usable_spans, route, route_info, report, templates=None):
    target = int(template["target_duration"])
    source_segments = pick_segments_from_spans(usable_spans, target, route)
    arc = route_info["arc"]
    title_base = report.get("title") or report.get("media_info", {}).get("filename", "这条视频")
    route_template = (templates or {}).get(route, {})
    voice_lines = []
    for index, segment in enumerate(source_segments):
        role = segment.get("role") or arc[min(index, len(arc) - 1)]
        if index == 0:
            hook_patterns = route_template.get("hook_patterns") or []
            voice_lines.append(hook_patterns[0] if hook_patterns else make_hook_line(route, title_base))
        elif index == len(source_segments) - 1:
            voice_lines.append(make_payoff_line(route))
        else:
            voice_lines.append(make_body_line(route, role))
    return {
        "id": template["id"],
        "name": template["name"],
        "target_duration": target,
        "purpose": template["purpose"],
        "hook": voice_lines[0] if voice_lines else make_hook_line(route, title_base),
        "source_segments": source_segments,
        "voiceover_script_cn": voice_lines,
        "title_ideas": build_title_ideas(route, title_base),
        "template_rules": {
            "must_have": route_template.get("must_have", []),
            "avoid": route_template.get("avoid", []),
            "subtitle_style": route_template.get("subtitle_style", ""),
            "audio_style": route_template.get("audio_style", ""),
        },
    }


def make_hook_line(route, title_base):
    if route == "news_commentary":
        return "先说结论，这件事真正影响的是后面的变化。"
    if route == "sports_highlight":
        return "这一下就是全场最关键的转折点。"
    if route == "mechanical_challenge":
        return "这辆小车到底能不能过这座窄桥，先看最危险的一下。"
    if route == "tutorial_knowledge":
        return "你只要记住这个方法，后面会省很多时间。"
    if route == "product_showcase":
        return "这个东西值不值得用，看完这个场景就知道。"
    if route == "game_highlight":
        return "这波操作离谱的地方，马上就来了。"
    if route == "story_reversal":
        return "一开始你以为很正常，但后面会突然反转。"
    return "先看最关键的画面，后面才知道为什么。"


def make_body_line(route, role):
    if route == "news_commentary":
        return f"这里的重点是{role}，别被表面信息带偏。"
    if route == "sports_highlight":
        return f"{role}这一段节奏很快，机会就是这样被打出来的。"
    if route == "mechanical_challenge":
        return f"{role}，真正的问题开始暴露出来了。"
    if route == "tutorial_knowledge":
        return f"{role}，这一步决定最后效果。"
    if route == "product_showcase":
        return f"{role}，这个细节才是实际使用时最重要的。"
    if route == "game_highlight":
        return f"{role}，局势从这里开始变味。"
    if route == "story_reversal":
        return f"{role}，信息差就在这里埋下了。"
    return f"{role}，这段负责把看点往前推。"


def make_payoff_line(route):
    if route == "news_commentary":
        return "所以这条视频最该看的，不是热闹，而是后续影响。"
    if route == "sports_highlight":
        return "最后结果能打出来，前面的铺垫一个都没浪费。"
    if route == "mechanical_challenge":
        return "能不能成功，其实从这个细节已经能看出来。"
    if route == "tutorial_knowledge":
        return "照这个顺序做，结果会稳定很多。"
    if route == "product_showcase":
        return "适不适合你，关键就看这个使用场景。"
    if route == "game_highlight":
        return "这就是这段高光最爽的地方。"
    if route == "story_reversal":
        return "反转出来以后，前面的细节全都对上了。"
    return "这就是这条素材最值得剪出来的核心。"


def build_title_ideas(route, title_base):
    if route == "mechanical_challenge":
        return ["这辆乐高车能过窄桥吗？", "最危险的一段来了", "小车挑战窄桥，结局有点意外"]
    if route == "sports_highlight":
        return ["全场最关键一回合", "这个瞬间直接改变比赛", "高光不是偶然，是连续压迫"]
    if route == "news_commentary":
        return ["这件事真正的重点在后面", "别只看热闹，关键变化来了", "一分钟看懂这件事"]
    if route == "tutorial_knowledge":
        return ["这个方法比你想的简单", "按这个顺序做就稳了", "很多人第一步就做错了"]
    if route == "product_showcase":
        return ["值不值得买，看这个场景", "这个细节决定体验", "真实使用后才知道差别"]
    if route == "game_highlight":
        return ["这波操作真的离谱", "局势突然反转", "最爽的一段来了"]
    return [f"{str(title_base)[:18]} 的关键看点", "先看这一段，后面才有意思", "这条素材最值得剪的一版"]


def apply_director_plan(llm, fallback_plan, duration):
    if not (llm.get("used") and isinstance(llm.get("result"), dict)):
        return fallback_plan, "fallback_rules"
    obj = llm["result"]
    route = obj.get("route")
    if route not in ROUTES:
        obj["route"] = fallback_plan["route"]
        obj["route_label"] = fallback_plan["route_label"]
    obj["route_label"] = obj.get("route_label") or ROUTES[obj["route"]]["label"]
    obj["confidence"] = obj.get("confidence") or fallback_plan["confidence"]
    obj["material_verdict"] = obj.get("material_verdict") or fallback_plan["material_verdict"]
    obj["verdict_reason"] = obj.get("verdict_reason") or fallback_plan["verdict_reason"]
    obj["usable_spans"] = normalize_spans(obj.get("usable_spans"), duration) or fallback_plan["usable_spans"]
    obj["excluded_spans"] = normalize_spans(obj.get("excluded_spans"), duration)
    if not obj.get("global_style"):
        obj["global_style"] = fallback_plan["global_style"]
    clean_variants = []
    for template in VARIANT_TEMPLATES:
        match = None
        for item in obj.get("variants", []) or []:
            if item.get("id") == template["id"]:
                match = item
                break
        if not match:
            for item in obj.get("variants", []) or []:
                if int(item.get("target_duration") or 0) == int(template["target_duration"]):
                    match = item
                    break
        if not match:
            match = next((x for x in fallback_plan["variants"] if x["id"] == template["id"]), None)
        match = dict(match or {})
        match["id"] = match.get("id") or template["id"]
        match["name"] = match.get("name") or template["name"]
        match["target_duration"] = int(match.get("target_duration") or template["target_duration"])
        match["source_segments"] = normalize_variant_segments(match.get("source_segments"), obj["usable_spans"], obj["excluded_spans"], duration)
        if not match["source_segments"]:
            fallback = next((x for x in fallback_plan["variants"] if x["id"] == template["id"]), {})
            match["source_segments"] = fallback.get("source_segments", [])
        voice = match.get("voiceover_script_cn") or []
        if isinstance(voice, str):
            voice = [voice]
        voice = [dual_render.clean_voiceover_text(str(line)) for line in voice if dual_render.clean_voiceover_text(str(line))]
        if not voice:
            fallback = next((x for x in fallback_plan["variants"] if x["id"] == template["id"]), {})
            voice = fallback.get("voiceover_script_cn", [])
        match["voiceover_script_cn"] = voice
        if not match.get("title_ideas"):
            fallback = next((x for x in fallback_plan["variants"] if x["id"] == template["id"]), {})
            match["title_ideas"] = fallback.get("title_ideas", [])
        clean_variants.append(match)
    obj["variants"] = clean_variants
    return obj, "llm_director"


def apply_visual_gate(director_plan, visual_report):
    if not visual_report:
        return director_plan
    verdict = (visual_report.get("visual_verdict") or {}).get("level")
    score = int((visual_report.get("visual_verdict") or {}).get("score") or 0)
    reason = (visual_report.get("visual_verdict") or {}).get("reason", "")
    if verdict == "reject":
        director_plan["material_verdict"] = "reject"
        director_plan["verdict_reason"] = f"视觉扫描未过门槛：{reason}"
    elif verdict == "limited" and director_plan.get("material_verdict") == "usable":
        director_plan["material_verdict"] = "limited"
        director_plan["verdict_reason"] = f"视觉扫描评级有限：{reason}"
    director_plan.setdefault("gates", {})
    director_plan["gates"]["visual"] = {
        "level": verdict,
        "score": score,
        "reason": reason,
    }
    return director_plan


def score_variant(variant, director_plan, material_report, visual_report=None, templates=None):
    route = director_plan.get("route") or "generic_mix"
    template = (templates or {}).get(route, {})
    segments = variant.get("source_segments", []) or []
    voice = variant.get("voiceover_script_cn", []) or []
    target = float(variant.get("target_duration") or 0)
    actual = sum(max(0.0, float(s.get("end", 0)) - float(s.get("start", 0))) for s in segments)
    media = material_report.get("media_info", {})
    visual = (visual_report or {}).get("visual_verdict", {})

    subscores = {
        "hook": 50,
        "structure": 50,
        "visual_quality": 50,
        "pacing": 50,
        "voiceover": 50,
        "route_fit": 50,
    }
    issues = []

    if segments:
        first_duration = float(segments[0].get("end", 0)) - float(segments[0].get("start", 0))
        hook_text = (variant.get("hook") or (voice[0] if voice else "") or "").strip()
        if first_duration <= 4 and len(hook_text) >= 6:
            subscores["hook"] += 30
        elif first_duration <= 6:
            subscores["hook"] += 15
        else:
            issues.append("开头片段偏长，钩子可能不够快。")
    else:
        subscores["hook"] -= 40
        issues.append("没有可用片段。")

    if len(segments) >= 5:
        subscores["structure"] += 25
    elif len(segments) >= 3:
        subscores["structure"] += 10
    else:
        subscores["structure"] -= 25
        issues.append("分镜数量太少，故事容易断。")

    if target and abs(actual - target) <= max(5, target * 0.2):
        subscores["pacing"] += 22
    elif actual < 10:
        subscores["pacing"] -= 30
        issues.append("实际片段时长太短。")
    else:
        issues.append("实际时长和目标时长偏差较大。")

    width = int(media.get("width") or 0)
    height = int(media.get("height") or 0)
    if width >= 1080 or height >= 1080:
        subscores["visual_quality"] += 25
    elif width >= 720 or height >= 720:
        subscores["visual_quality"] += 8
    else:
        subscores["visual_quality"] -= 22
        issues.append(f"源分辨率 {width}x{height} 偏低。")
    if visual.get("level") == "usable":
        subscores["visual_quality"] += 20
    elif visual.get("level") == "limited":
        subscores["visual_quality"] -= 5
    elif visual.get("level") == "reject":
        subscores["visual_quality"] -= 25
        issues.append("视觉扫描未过门槛。")

    long_lines = [line for line in voice if len(str(line)) > 28]
    if voice and len(voice) >= max(1, len(segments) - 1):
        subscores["voiceover"] += 20
    else:
        subscores["voiceover"] -= 15
        issues.append("解说句数不足。")
    if long_lines:
        subscores["voiceover"] -= min(25, len(long_lines) * 6)
        issues.append("存在过长字幕/解说句。")

    must_have = template.get("must_have", [])
    combined = " ".join([str(x.get("role", "")) for x in segments] + [str(x) for x in voice])
    synonym_map = {
        "挑战目标清晰": ["hook", "setup", "挑战", "目标", "跨桥", "过桥", "窄桥", "level"],
        "失败或卡点": ["conflict", "失败", "卡住", "掉落", "翻车", "悬空"],
        "变量变化": ["escalation", "改装", "升级", "换轮", "组装", "拆解", "新车"],
        "结果/反转": ["payoff", "ending", "成功", "通过", "对勾", "反转", "结果"],
    }
    hit_count = 0
    for item in must_have:
        tokens = [token for token in re.split(r"[/、\s，,]+", item) if token]
        expanded = list(tokens)
        expanded.extend(synonym_map.get(item, []))
        if any(token and token in combined for token in expanded):
            hit_count += 1
    if must_have:
        subscores["route_fit"] += int(25 * hit_count / max(1, len(must_have)))
        if hit_count < max(1, len(must_have) // 2):
            issues.append("类型模板关键点覆盖不足。")
    else:
        subscores["route_fit"] += 5

    subscores = {k: max(0, min(100, int(v))) for k, v in subscores.items()}
    total = int(round(
        subscores["hook"] * 0.22
        + subscores["structure"] * 0.18
        + subscores["visual_quality"] * 0.22
        + subscores["pacing"] * 0.14
        + subscores["voiceover"] * 0.14
        + subscores["route_fit"] * 0.10
    ))
    if total >= 78:
        level = "strong"
    elif total >= 62:
        level = "usable"
    elif total >= 45:
        level = "weak"
    else:
        level = "reject"
    return {
        "score": total,
        "level": level,
        "subscores": subscores,
        "issues": issues,
        "actual_duration": round(actual, 2),
    }


def local_repair_variant(variant, director_plan, templates=None):
    route = director_plan.get("route") or "generic_mix"
    template = (templates or {}).get(route, {})
    repaired = json.loads(json.dumps(variant, ensure_ascii=False))
    voice = [dual_render.clean_voiceover_text(str(line)) for line in repaired.get("voiceover_script_cn", [])]
    voice = [line for line in voice if line]
    hook_patterns = template.get("hook_patterns") or []
    if hook_patterns:
        if voice:
            voice[0] = hook_patterns[0]
        else:
            voice = [hook_patterns[0]]
        repaired["hook"] = hook_patterns[0]
    compact_voice = []
    for line in voice:
        if len(line) <= 28:
            compact_voice.append(line)
            continue
        parts = dual_render.split_subtitle_chunks(line, max_chars_per_line=14, max_lines=2)
        compact_voice.extend(parts[:2])
    repaired["voiceover_script_cn"] = compact_voice[:max(1, len(repaired.get("source_segments", [])))]
    if repaired.get("source_segments"):
        first = repaired["source_segments"][0]
        if float(first.get("end", 0)) - float(first.get("start", 0)) > 4:
            first["end"] = round(float(first["start"]) + 3.5, 2)
            first["reason"] = (first.get("reason", "") + "；本地返工压缩开头钩子").strip("；")
    repaired["repair_notes"] = repaired.get("repair_notes", []) + ["本地评分卡自动返工：压缩钩子、清理长字幕、套用类型模板钩子。"]
    return repaired


def score_and_repair_plan(director_plan, material_report, visual_report=None, templates=None, min_score=62):
    variants = []
    scorecards = []
    for variant in director_plan.get("variants", []) or []:
        score = score_variant(variant, director_plan, material_report, visual_report, templates)
        final_variant = variant
        repaired = False
        if score.get("score", 0) < min_score and director_plan.get("material_verdict") != "reject":
            candidate = local_repair_variant(variant, director_plan, templates)
            repaired_score = score_variant(candidate, director_plan, material_report, visual_report, templates)
            if repaired_score.get("score", 0) >= score.get("score", 0):
                final_variant = candidate
                score = repaired_score
                repaired = True
        final_variant["viral_scorecard"] = score
        final_variant["auto_repaired"] = repaired
        variants.append(final_variant)
        scorecards.append({
            "variant_id": final_variant.get("id"),
            "name": final_variant.get("name"),
            "score": score,
            "auto_repaired": repaired,
        })
    director_plan["variants"] = variants
    director_plan["scorecards"] = scorecards
    if director_plan.get("material_verdict") != "reject":
        best = max([row["score"]["score"] for row in scorecards], default=0)
        if best < 45:
            director_plan["material_verdict"] = "reject"
            director_plan["verdict_reason"] = f"所有候选版本评分过低，最高 {best} 分，拒绝硬剪。"
        elif best < min_score:
            director_plan["material_verdict"] = "limited"
            director_plan["verdict_reason"] = f"候选版本评分偏低，最高 {best} 分，只建议人工复核后出片。"
    return director_plan


def ask_llm_to_revise_plan(director_plan, material_report, visual_report=None, templates=None):
    system = (
        "你是短视频成片质检总监。你会根据评分卡问题修订方案。"
        "只能返回修订后的 director_plan JSON，不要解释。"
    )
    user = {
        "task": "修订低分候选，让它更像稳定爆款候选片。保持素材片段不能超出 usable_spans，不能使用 excluded_spans。",
        "director_plan": director_plan,
        "material_report": compact_report(material_report),
        "material_visual_scan": compact_visual_scan(visual_report),
        "route_templates": templates or {},
        "revision_rules": [
            "前3秒必须是强钩子。",
            "每个版本必须有清楚结构，不要只有堆镜头。",
            "字幕每句尽量短，不要内部标签。",
            "素材质量差时宁可 limited/reject，不要硬做。",
        ],
    }
    llm = call_llm_json(system, json.dumps(user, ensure_ascii=False), timeout=240)
    if llm.get("used") and isinstance(llm.get("result"), dict):
        return llm["result"], llm
    return director_plan, llm


def span_overlap(a_start, a_end, span):
    start = max(float(a_start), float(span["start"]))
    end = min(float(a_end), float(span["end"]))
    if end - start >= 0.5:
        return start, end
    return None


def trim_against_excluded(start, end, excluded):
    pieces = [{"start": float(start), "end": float(end)}]
    for span in excluded:
        next_pieces = []
        for piece in pieces:
            overlap = span_overlap(piece["start"], piece["end"], span)
            if not overlap:
                next_pieces.append(piece)
                continue
            o_start, o_end = overlap
            if piece["start"] < o_start:
                next_pieces.append({"start": piece["start"], "end": o_start})
            if o_end < piece["end"]:
                next_pieces.append({"start": o_end, "end": piece["end"]})
        pieces = next_pieces
    pieces = [p for p in pieces if p["end"] - p["start"] >= 0.8]
    if not pieces:
        return None
    pieces.sort(key=lambda item: item["end"] - item["start"], reverse=True)
    return pieces[0]


def normalize_variant_segments(segments, usable, excluded, duration):
    normalized = []
    for index, item in enumerate(segments or []):
        try:
            start = clamp(float(item.get("start", 0)), 0, duration)
            end = clamp(float(item.get("end", 0)), 0, duration)
        except Exception:
            continue
        if end <= start:
            continue
        clipped = None
        if usable:
            candidates = []
            for span in usable:
                overlap = span_overlap(start, end, span)
                if overlap:
                    candidates.append({"start": overlap[0], "end": overlap[1]})
            if candidates:
                candidates.sort(key=lambda row: row["end"] - row["start"], reverse=True)
                clipped = candidates[0]
        else:
            clipped = {"start": start, "end": end}
        if not clipped:
            continue
        clipped = trim_against_excluded(clipped["start"], clipped["end"], excluded)
        if not clipped:
            continue
        normalized.append({
            "start": round(clipped["start"], 2),
            "end": round(clipped["end"], 2),
            "role": str(item.get("role") or f"片段{index + 1}"),
            "reason": str(item.get("reason") or ""),
        })
    return normalized


def renderable_segments(source_segments):
    planned = []
    cursor = 0.0
    for item in source_segments:
        duration = max(1.0, float(item["end"]) - float(item["start"]))
        planned.append({
            "timeline_start": cursor,
            "timeline_end": cursor + duration,
            "duration": duration,
            "desc": item.get("role", ""),
            "label": item.get("role", ""),
            "bucket": "generic",
            "source_bucket": "factory",
            "source_start": float(item["start"]),
            "source_end": float(item["end"]),
            "source_material_part": f"{format_time(item['start'])}-{format_time(item['end'])}",
            "source_strategy": item.get("reason", ""),
        })
        cursor += duration
    return planned


def total_segment_duration(segments):
    return round(sum(max(0.0, float(item.get("source_end", item.get("end", 0))) - float(item.get("source_start", item.get("start", 0)))) for item in segments), 2)


def write_concat_file(clip_paths, concat_txt):
    dual_render.write_concat_file(clip_paths, str(concat_txt))


def render_variant(material_video, variant, outdir):
    outdir = Path(outdir)
    clips_dir = outdir / "clips"
    planned_segments = renderable_segments(variant["source_segments"])
    clips = dual_render.make_concat_clips(str(material_video), planned_segments, clips_dir)
    concat_txt = outdir / "concat.txt"
    write_concat_file(clips, concat_txt)
    silent_video = outdir / "silent_compilation.mp4"
    dual_render.render_silent_video(str(concat_txt), str(silent_video))
    duration = total_segment_duration(planned_segments)
    voice_lines = [dual_render.clean_voiceover_text(str(line)) for line in variant.get("voiceover_script_cn", [])]
    voice_lines = [line for line in voice_lines if line]
    if planned_segments and voice_lines:
        voice_lines = voice_lines[:len(planned_segments)]
    if not voice_lines:
        voice_lines = [dual_render.clean_voiceover_text(str(variant.get("hook") or "")) or "自动生成测试旁白。"]
    subtitles = dual_render.build_subtitles_from_voiceover(
        voice_lines,
        output_segments=planned_segments,
        subtitle_style={"max_chars_per_line": 14, "max_lines": 2},
        total_duration=duration,
    )
    srt = outdir / "auto_subtitles.srt"
    dual_render.write_srt(subtitles, str(srt))
    wav = outdir / "voiceover.wav"
    tts_info = dual_render.render_tts_audio_with_espeak(voice_lines, str(wav))
    output_video = outdir / f"{safe_slug(variant.get('name', variant.get('id', 'variant')))}.mp4"
    source_audio = outdir / "source_audio_bed.wav"
    audio_bed_info = render_source_audio_bed(material_video, variant["source_segments"], source_audio)
    mux_with_voice_bed_and_subs(str(silent_video), str(wav), str(source_audio) if source_audio.exists() else "", str(srt), str(output_video))
    expected = variant.get("viral_scorecard", {}).get("actual_duration") or duration
    review = post_review.review_video(
        str(output_video),
        outdir / "post_review",
        expected_min=max(8, min(20, float(expected) * 0.6)),
        expected_max=max(25, float(expected) * 1.6),
    )
    return {
        "variant_id": variant.get("id"),
        "name": variant.get("name"),
        "output_video": str(output_video),
        "silent_video": str(silent_video),
        "srt": str(srt),
        "voiceover_wav": str(wav),
        "tts": tts_info,
        "audio_bed": audio_bed_info,
        "planned_duration": duration,
        "source_segments": variant.get("source_segments", []),
        "title_ideas": variant.get("title_ideas", []),
        "viral_scorecard": variant.get("viral_scorecard", {}),
        "auto_repaired": variant.get("auto_repaired", False),
        "post_review": review,
    }


def render_source_audio_bed(material_video, source_segments, out_wav):
    out_wav = Path(out_wav)
    clips_dir = out_wav.parent / "audio_bed_clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clip_paths = []
    for index, seg in enumerate(source_segments, 1):
        start = float(seg.get("start", 0))
        end = float(seg.get("end", start + 1))
        dur = max(0.5, end - start)
        clip = clips_dir / f"audio_{index:02d}.wav"
        cmd = [
            analyzer.tool_cmd("ffmpeg"),
            "-y",
            "-ss",
            f"{start:.2f}",
            "-i",
            str(material_video),
            "-t",
            f"{dur:.2f}",
            "-vn",
            "-ac",
            "2",
            "-ar",
            "44100",
            "-af",
            "volume=0.22",
            str(clip),
        ]
        run(cmd, check=False)
        if clip.exists() and clip.stat().st_size > 0:
            clip_paths.append(clip)
    if not clip_paths:
        return {"used": False, "reason": "no_source_audio"}
    concat_txt = out_wav.parent / "audio_bed_concat.txt"
    concat_txt.write_text("\n".join([f"file '{p.as_posix()}'" for p in clip_paths]), encoding="utf-8")
    cmd = [
        analyzer.tool_cmd("ffmpeg"),
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_txt),
        "-ac",
        "2",
        "-ar",
        "44100",
        str(out_wav),
    ]
    run(cmd, check=False)
    return {
        "used": out_wav.exists() and out_wav.stat().st_size > 0,
        "path": str(out_wav),
        "clip_count": len(clip_paths),
    }


def mux_with_voice_bed_and_subs(silent_video, voice_wav, bed_wav, srt_file, out_video):
    vf = (
        f"subtitles='{dual_render.ffmpeg_filter_path(srt_file)}':"
        "force_style='Fontsize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        "BorderStyle=3,Outline=2,Shadow=0,Alignment=2'"
    )
    if bed_wav and Path(bed_wav).exists():
        cmd = [
            analyzer.tool_cmd("ffmpeg"),
            "-y",
            "-i",
            silent_video,
            "-i",
            voice_wav,
            "-i",
            bed_wav,
            "-filter_complex",
            "[1:a]volume=1.0[a1];[2:a]volume=0.38[a2];[a1][a2]amix=inputs=2:duration=longest:dropout_transition=0[a]",
            "-map",
            "0:v",
            "-map",
            "[a]",
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            out_video,
        ]
        run(cmd)
    else:
        dual_render.mux_with_audio_and_subs(silent_video, voice_wav, srt_file, out_video)


def probe_output(video):
    try:
        probe = analyzer.ffprobe_json(str(video))
        return analyzer.extract_media_info(probe, str(video))
    except Exception as exc:
        return {"error": str(exc), "path": str(video)}


def quality_check(material_report, director_plan, rendered, material_visual=None):
    checks = []
    media = material_report.get("media_info", {})
    source_width = int(media.get("width") or 0)
    source_height = int(media.get("height") or 0)
    if source_width < 720 or source_height < 720:
        checks.append({
            "level": "warning",
            "code": "source_resolution_low",
            "message": f"源视频分辨率为 {source_width}x{source_height}，能出片但清晰度上限低。",
        })
    if director_plan.get("material_verdict") == "reject":
        checks.append({
            "level": "error",
            "code": "material_rejected",
            "message": director_plan.get("verdict_reason", "素材被总导演判定不适合硬剪。"),
        })
    if not director_plan.get("usable_spans"):
        checks.append({"level": "error", "code": "no_usable_spans", "message": "没有可用片段。"})
    if material_visual:
        verdict = material_visual.get("visual_verdict", {})
        if verdict.get("level") == "reject":
            checks.append({
                "level": "error",
                "code": "visual_scan_reject",
                "message": f"视觉扫描评级拒绝：{verdict.get('reason')}",
            })
        elif verdict.get("level") == "limited":
            checks.append({
                "level": "warning",
                "code": "visual_scan_limited",
                "message": f"视觉扫描评级有限：{verdict.get('reason')}",
            })
        if not material_visual.get("candidate_windows"):
            checks.append({
                "level": "error",
                "code": "no_visual_candidates",
                "message": "视觉扫描没有找到候选高光窗口。",
            })
    for item in rendered:
        info = probe_output(item.get("output_video"))
        item["output_probe"] = info
        if info.get("width") != 720 or info.get("height") != 1280:
            checks.append({
                "level": "error",
                "code": "bad_output_size",
                "message": f"{item.get('name')} 输出尺寸不是 720x1280。",
            })
        dur = float(info.get("duration_seconds") or 0)
        if dur < 10:
            checks.append({
                "level": "error",
                "code": "output_too_short",
                "message": f"{item.get('name')} 时长过短。",
            })
        if item.get("tts", {}).get("engine") == "silent_fallback":
            checks.append({
                "level": "warning",
                "code": "tts_silent_fallback",
                "message": f"{item.get('name')} 没拿到可用配音，使用了静音占位。",
            })
        score = item.get("viral_scorecard") or {}
        if score.get("level") in ("weak", "reject"):
            checks.append({
                "level": "warning" if score.get("level") == "weak" else "error",
                "code": "low_viral_score",
                "message": f"{item.get('name')} 爆款评分偏低：{score.get('score')} 分。",
            })
        review = item.get("post_review") or {}
        if review.get("verdict") == "reject":
            checks.append({
                "level": "error",
                "code": "post_review_reject",
                "message": f"{item.get('name')} 成片复看未通过：{review.get('score')} 分。",
            })
        elif review.get("verdict") == "limited":
            checks.append({
                "level": "warning",
                "code": "post_review_limited",
                "message": f"{item.get('name')} 成片复看有限通过：{review.get('score')} 分。",
            })
    return checks


def write_report(outdir, payload):
    outdir = Path(outdir)
    json_path = outdir / "viral_factory_manifest.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    plan = payload["director_plan"]
    effective_spans = payload.get("effective_usable_spans", [])
    lines = [
        f"# {payload.get('title', '全能爆款候选机报告')}",
        "",
        f"- 路线：{plan.get('route_label')} (`{plan.get('route')}`)",
        f"- 总导演来源：{payload.get('plan_source')}",
        f"- 素材结论：{plan.get('material_verdict')}，{plan.get('verdict_reason')}",
        f"- 有效可用片段：{spans_total(effective_spans)} 秒",
        f"- 视觉证据图：{payload.get('material_visual_scan', {}).get('contact_sheet') or '未生成'}",
        f"- 素材逐秒帧缓存：{payload.get('material_frame_cache', {}).get('frame_count') or 0} 帧 / "
        f"{payload.get('material_frame_cache', {}).get('group_count') or 0} 组",
        "",
        "## 输出成片",
    ]
    for item in payload.get("rendered_variants", []):
        review = item.get("post_review") or {}
        lines.append(
            f"- {item.get('name')}: {item.get('output_video')} "
            f"复看={review.get('verdict', '未复看')}/{review.get('score', '')}"
        )
        if review.get("contact_sheet"):
            lines.append(f"  - 复看证据图：{review.get('contact_sheet')}")
    lines.extend(["", "## 质检"])
    for check in payload.get("quality_checks", []):
        lines.append(f"- [{check.get('level')}] {check.get('message')}")
    if not payload.get("quality_checks"):
        lines.append("- 暂未发现硬性阻断问题。")
    lines.extend(["", "## 标题候选"])
    for item in payload.get("rendered_variants", []):
        for title in item.get("title_ideas", [])[:3]:
            lines.append(f"- {title}")
    lines.extend(["", "## 候选评分"])
    for item in plan.get("scorecards", []):
        score = item.get("score", {})
        lines.append(
            f"- {item.get('name')}: {score.get('score')} 分 / {score.get('level')}，"
            f"返工={item.get('auto_repaired')}"
        )
        for issue in score.get("issues", [])[:4]:
            lines.append(f"  - {issue}")
    lines.extend(["", "## 视觉候选"])
    for item in payload.get("material_visual_scan", {}).get("candidate_windows", [])[:12]:
        lines.append(
            f"- {format_time(item.get('start'))}-{format_time(item.get('end'))} "
            f"score={item.get('score')}：{item.get('reason')}"
        )
    if payload.get("material_frame_cache", {}).get("groups_preview"):
        lines.extend(["", "## 素材逐秒帧分组预览"])
        for group in payload.get("material_frame_cache", {}).get("groups_preview", [])[:6]:
            lines.append(
                f"- 第{group.get('group_index')}组：{format_time(group.get('start_second'))}-"
                f"{format_time(group.get('end_second'))}｜{group.get('frame_count')}帧"
            )
    md_path = outdir / "viral_factory_report.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return str(json_path), str(md_path)


def main():
    parser = argparse.ArgumentParser(description="全能爆款候选成片机：自动识别类型、规划、多版渲染、质检")
    parser.add_argument("--material-video", required=True)
    parser.add_argument("--example-video", default="")
    parser.add_argument("--outdir", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--render", action="store_true", help="真正渲染视频；不加时只生成方案")
    parser.add_argument("--max-variants", type=int, default=3)
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_PATH))
    parser.add_argument("--skip-visual-scan", action="store_true")
    parser.add_argument("--build-frame-cache", action="store_true", help="构建逐秒帧缓存和30帧分组清单")
    parser.add_argument("--fast", action="store_true", help="快速筛选模式：跳过慢速转写，缩短视觉扫描")
    parser.add_argument("--no-llm", action="store_true", help="不调用大模型，只用本地规则生成方案")
    parser.add_argument("--no-revise", action="store_true", help="关闭大模型二次自检改稿")
    parser.add_argument("--min-viral-score", type=int, default=62)
    parser.add_argument("--reuse-analysis", action="store_true", help="如果输出目录已有分析报告则复用")
    parser.add_argument("--max-scan-seconds", type=float, default=240)
    parser.add_argument("--sample-every", type=float, default=2.0)
    parser.add_argument("--max-frames", type=int, default=80)
    args = parser.parse_args()

    load_dotenv(args.env_file)
    templates = load_templates()

    material_video = Path(args.material_video)
    if not material_video.exists():
        raise SystemExit(f"material video not found: {material_video}")
    example_video = Path(args.example_video) if args.example_video else None
    if example_video and not example_video.exists():
        raise SystemExit(f"example video not found: {example_video}")

    title = args.title or material_video.stem
    outdir = Path(args.outdir) if args.outdir else DEFAULT_RUNS_DIR / f"viral-factory-{safe_slug(title)}-{now_stamp()}"
    outdir.mkdir(parents=True, exist_ok=True)

    if args.fast:
        os.environ["REPLICA_SKIP_WHISPER"] = "1"
        os.environ["REPLICA_FAST_ANALYSIS"] = "1"
        args.max_scan_seconds = min(args.max_scan_seconds, 90)
        args.sample_every = max(args.sample_every, 4)
        args.max_frames = min(args.max_frames, 30)

    material_report_path = outdir / "material_report.json"
    if args.reuse_analysis and material_report_path.exists():
        material_report = json.loads(material_report_path.read_text(encoding="utf-8"))
    else:
        material_report = analyzer.build_report(str(material_video), title=title)
        material_report_path.write_text(json.dumps(material_report, ensure_ascii=False, indent=2), encoding="utf-8")
    material_visual = None
    material_frame_cache = None
    if not args.skip_visual_scan:
        material_visual_path = outdir / "material_visual_scan" / "visual_scan.json"
        if args.reuse_analysis and material_visual_path.exists():
            material_visual = json.loads(material_visual_path.read_text(encoding="utf-8"))
        else:
            material_visual = visual_scan.scan_video(
                str(material_video),
                outdir / "material_visual_scan",
            max_scan_seconds=args.max_scan_seconds,
            sample_every=args.sample_every,
            max_frames=args.max_frames,
            quick=args.fast,
                title=title,
            )
    if args.build_frame_cache:
        material_frame_cache = frame_cache.build_frame_cache(
            str(material_video),
            outdir / "material_frame_cache",
            fps=1.0,
            max_width=640,
            group_size=30,
        )
    example_report = None
    example_visual = None
    example_frame_cache = None
    if example_video:
        example_report_path = outdir / "example_report.json"
        if args.reuse_analysis and example_report_path.exists():
            example_report = json.loads(example_report_path.read_text(encoding="utf-8"))
        else:
            example_report = analyzer.build_report(str(example_video), title=example_video.stem)
            example_report_path.write_text(json.dumps(example_report, ensure_ascii=False, indent=2), encoding="utf-8")
        if not args.skip_visual_scan:
            example_visual_path = outdir / "example_visual_scan" / "visual_scan.json"
            if args.reuse_analysis and example_visual_path.exists():
                example_visual = json.loads(example_visual_path.read_text(encoding="utf-8"))
            else:
                example_visual = visual_scan.scan_video(
                    str(example_video),
                    outdir / "example_visual_scan",
                    max_scan_seconds=min(args.max_scan_seconds, 180),
                    sample_every=args.sample_every,
                    max_frames=min(args.max_frames, 60),
                    quick=args.fast,
                    title=example_video.stem,
                )
        if args.build_frame_cache:
            example_frame_cache = frame_cache.build_frame_cache(
                str(example_video),
                outdir / "example_frame_cache",
                fps=1.0,
                max_width=640,
                group_size=30,
            )

    rule_route = route_by_rules(material_report, title)
    fallback_plan = build_fallback_director_plan(material_report, example_report, rule_route, material_visual, templates)
    duration = float(material_report.get("media_info", {}).get("duration_seconds") or 0)
    if args.no_llm or args.fast:
        llm = {"enabled": False, "used": False, "reason": "skipped_by_fast_or_no_llm"}
    else:
        llm = ask_llm_for_director_plan(material_report, example_report, rule_route, material_visual, example_visual, templates)
    director_plan, plan_source = apply_director_plan(llm, fallback_plan, duration)
    director_plan = apply_visual_gate(director_plan, material_visual)
    director_plan["variants"] = director_plan.get("variants", [])[:max(1, min(3, int(args.max_variants)))]
    director_plan = score_and_repair_plan(
        director_plan,
        material_report,
        material_visual,
        templates,
        min_score=max(0, min(100, int(args.min_viral_score))),
    )
    revision_llm = {"enabled": False, "used": False, "reason": "not_requested"}
    best_score = max([row.get("score", {}).get("score", 0) for row in director_plan.get("scorecards", [])], default=0)
    if (
        not args.fast
        and not args.no_llm
        and not args.no_revise
        and director_plan.get("material_verdict") != "reject"
        and best_score < int(args.min_viral_score)
    ):
        revised_plan, revision_llm = ask_llm_to_revise_plan(director_plan, material_report, material_visual, templates)
        revised_plan, _ = apply_director_plan({"used": True, "result": revised_plan}, director_plan, duration)
        revised_plan = apply_visual_gate(revised_plan, material_visual)
        director_plan = score_and_repair_plan(
            revised_plan,
            material_report,
            material_visual,
            templates,
            min_score=max(0, min(100, int(args.min_viral_score))),
        )

    rendered = []
    effective_spans = effective_usable_spans(director_plan.get("usable_spans", []), director_plan.get("excluded_spans", []))
    hard_reject = director_plan.get("material_verdict") == "reject" or not effective_spans
    if args.render and not hard_reject:
        for variant in director_plan.get("variants", []):
            if not variant.get("source_segments"):
                continue
            variant_outdir = outdir / variant.get("id", safe_slug(variant.get("name", "variant")))
            variant_outdir.mkdir(parents=True, exist_ok=True)
            rendered.append(render_variant(material_video, variant, variant_outdir))

    payload = {
        "title": title,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "material_video": str(material_video),
        "example_video": str(example_video) if example_video else "",
        "rule_route": rule_route,
        "llm": {
            "enabled": llm.get("enabled"),
            "used": llm.get("used"),
            "model": llm.get("model"),
            "base_url": llm.get("base_url"),
            "reason": llm.get("reason"),
        },
        "revision_llm": {
            "enabled": revision_llm.get("enabled"),
            "used": revision_llm.get("used"),
            "model": revision_llm.get("model"),
            "base_url": revision_llm.get("base_url"),
            "reason": revision_llm.get("reason"),
        },
        "plan_source": plan_source,
        "material_visual_scan": compact_visual_scan(material_visual),
        "material_frame_cache": compact_frame_cache(material_frame_cache),
        "example_visual_scan": compact_visual_scan(example_visual),
        "example_frame_cache": compact_frame_cache(example_frame_cache),
        "director_plan": director_plan,
        "effective_usable_spans": effective_spans,
        "rendered_variants": rendered,
        "render_requested": bool(args.render),
        "render_skipped_reason": "material_rejected_or_no_usable_spans" if args.render and hard_reject else "",
    }
    payload["quality_checks"] = quality_check(material_report, director_plan, rendered, material_visual)
    manifest, report = write_report(outdir, payload)
    print(json.dumps({
        "ok": True,
        "outdir": str(outdir),
        "manifest": manifest,
        "report": report,
        "route": director_plan.get("route"),
        "route_label": director_plan.get("route_label"),
        "plan_source": plan_source,
        "rendered": [item.get("output_video") for item in rendered],
        "quality_checks": payload["quality_checks"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="全能爆款候选成片机：自动识别类型、规划、多版渲染、质检")
    parser.add_argument("--material-video", required=True)
    parser.add_argument("--example-video", default="")
    parser.add_argument("--outdir", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--max-variants", type=int, default=3)
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_PATH))
    parser.add_argument("--skip-visual-scan", action="store_true")
    parser.add_argument("--build-frame-cache", action="store_true")
    parser.add_argument("--fast", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--no-revise", action="store_true")
    parser.add_argument("--min-viral-score", type=int, default=62)
    parser.add_argument("--reuse-analysis", action="store_true")
    parser.add_argument("--max-scan-seconds", type=float, default=240)
    parser.add_argument("--sample-every", type=float, default=2.0)
    parser.add_argument("--max-frames", type=int, default=80)
    parser.add_argument("--group-vision", action="store_true")
    parser.add_argument("--group-size", type=int, default=DEFAULT_PRECISION_GROUP_SIZE)
    parser.add_argument("--limit-example-groups", type=int, default=0)
    parser.add_argument("--limit-material-groups", type=int, default=0)
    parser.add_argument("--start-example-group", type=int, default=0)
    parser.add_argument("--end-example-group", type=int, default=0)
    parser.add_argument("--start-material-group", type=int, default=0)
    parser.add_argument("--end-material-group", type=int, default=0)
    args = parser.parse_args()

    load_dotenv(args.env_file)
    templates = load_templates()

    material_video = Path(args.material_video)
    if not material_video.exists():
        raise SystemExit(f"material video not found: {material_video}")
    example_video = Path(args.example_video) if args.example_video else None
    if example_video and not example_video.exists():
        raise SystemExit(f"example video not found: {example_video}")

    title = args.title or material_video.stem
    outdir = Path(args.outdir) if args.outdir else DEFAULT_RUNS_DIR / f"viral-factory-{safe_slug(title)}-{now_stamp()}"
    outdir.mkdir(parents=True, exist_ok=True)

    if args.fast:
        os.environ["REPLICA_SKIP_WHISPER"] = "1"
        os.environ["REPLICA_FAST_ANALYSIS"] = "1"
        args.max_scan_seconds = min(args.max_scan_seconds, 90)
        args.sample_every = max(args.sample_every, 4)
        args.max_frames = min(args.max_frames, 30)

    material_report_path = outdir / "material_report.json"
    if args.reuse_analysis and material_report_path.exists():
        material_report = json.loads(material_report_path.read_text(encoding="utf-8"))
    else:
        material_report = analyzer.build_report(str(material_video), title=title)
        material_report_path.write_text(json.dumps(material_report, ensure_ascii=False, indent=2), encoding="utf-8")

    material_visual = None
    material_frame_cache = None
    example_report = None
    example_visual = None
    example_frame_cache = None
    group_pipeline = None

    if not args.skip_visual_scan:
        material_visual_path = outdir / "material_visual_scan" / "visual_scan.json"
        if args.reuse_analysis and material_visual_path.exists():
            material_visual = json.loads(material_visual_path.read_text(encoding="utf-8"))
        else:
            material_visual = visual_scan.scan_video(
                str(material_video),
                outdir / "material_visual_scan",
                max_scan_seconds=args.max_scan_seconds,
                sample_every=args.sample_every,
                max_frames=args.max_frames,
                quick=args.fast,
                title=title,
            )

    if args.build_frame_cache or args.group_vision:
        material_frame_cache = frame_cache.build_frame_cache(
            str(material_video),
            outdir / "material_frame_cache",
            fps=1.0,
            max_width=640,
            group_size=args.group_size,
            reuse_existing=True,
        )

    if example_video:
        example_report_path = outdir / "example_report.json"
        if args.reuse_analysis and example_report_path.exists():
            example_report = json.loads(example_report_path.read_text(encoding="utf-8"))
        else:
            example_report = analyzer.build_report(str(example_video), title=example_video.stem)
            example_report_path.write_text(json.dumps(example_report, ensure_ascii=False, indent=2), encoding="utf-8")

        if not args.skip_visual_scan:
            example_visual_path = outdir / "example_visual_scan" / "visual_scan.json"
            if args.reuse_analysis and example_visual_path.exists():
                example_visual = json.loads(example_visual_path.read_text(encoding="utf-8"))
            else:
                example_visual = visual_scan.scan_video(
                    str(example_video),
                    outdir / "example_visual_scan",
                    max_scan_seconds=min(args.max_scan_seconds, 180),
                    sample_every=args.sample_every,
                    max_frames=min(args.max_frames, 60),
                    quick=args.fast,
                    title=example_video.stem,
                )

        if args.build_frame_cache or args.group_vision:
            example_frame_cache = frame_cache.build_frame_cache(
                str(example_video),
                outdir / "example_frame_cache",
                fps=1.0,
                max_width=640,
                group_size=args.group_size,
                reuse_existing=True,
            )

    rule_route = route_by_rules(material_report, title)
    fallback_plan = build_fallback_director_plan(material_report, example_report, rule_route, material_visual, templates)

    use_group_vision = bool(args.group_vision and example_video and not args.no_llm and not args.fast)
    if use_group_vision:
        group_pipeline = run_group_replica_pipeline(
            material_report,
            example_report,
            material_frame_cache,
            example_frame_cache,
            outdir,
            fast=args.fast,
            no_llm=args.no_llm,
            reuse_analysis=args.reuse_analysis,
            group_size=args.group_size,
            limit_example_groups=args.limit_example_groups,
            limit_material_groups=args.limit_material_groups,
            start_example_group=args.start_example_group,
            end_example_group=args.end_example_group,
            start_material_group=args.start_material_group,
            end_material_group=args.end_material_group,
        )
        if group_pipeline and group_pipeline.get("group_alignment"):
            fallback_plan = build_plan_from_group_alignment(
                material_report,
                example_report,
                rule_route,
                group_pipeline["group_alignment"],
                templates,
            )

    duration = float(material_report.get("media_info", {}).get("duration_seconds") or 0)
    if use_group_vision and group_pipeline and group_pipeline.get("group_alignment"):
        llm = {
            "enabled": True,
            "used": True,
            "model": ((group_pipeline.get("group_alignment") or {}).get("llm") or {}).get("model"),
            "base_url": ((group_pipeline.get("group_alignment") or {}).get("llm") or {}).get("base_url"),
            "reason": "group_alignment_pipeline",
            "result": fallback_plan,
        }
        plan_source = "group_vision_alignment"
    elif args.no_llm or args.fast:
        llm = {"enabled": False, "used": False, "reason": "skipped_by_fast_or_no_llm"}
        plan_source = "fallback_rules"
    else:
        llm = ask_llm_for_director_plan(material_report, example_report, rule_route, material_visual, example_visual, templates)
        _, plan_source = apply_director_plan(llm, fallback_plan, duration)

    director_plan, _ = apply_director_plan(llm, fallback_plan, duration)
    director_plan = apply_visual_gate(director_plan, material_visual)
    director_plan["variants"] = director_plan.get("variants", [])[:max(1, min(3, int(args.max_variants)))]
    director_plan = score_and_repair_plan(
        director_plan,
        material_report,
        material_visual,
        templates,
        min_score=max(0, min(100, int(args.min_viral_score))),
    )

    revision_llm = {"enabled": False, "used": False, "reason": "not_requested"}
    best_score = max([row.get("score", {}).get("score", 0) for row in director_plan.get("scorecards", [])], default=0)
    if (
        not args.fast
        and not args.no_llm
        and not args.no_revise
        and director_plan.get("material_verdict") != "reject"
        and best_score < int(args.min_viral_score)
        and not use_group_vision
    ):
        revised_plan, revision_llm = ask_llm_to_revise_plan(director_plan, material_report, material_visual, templates)
        revised_plan, _ = apply_director_plan({"used": True, "result": revised_plan}, director_plan, duration)
        revised_plan = apply_visual_gate(revised_plan, material_visual)
        director_plan = score_and_repair_plan(
            revised_plan,
            material_report,
            material_visual,
            templates,
            min_score=max(0, min(100, int(args.min_viral_score))),
        )

    rendered = []
    effective_spans = effective_usable_spans(director_plan.get("usable_spans", []), director_plan.get("excluded_spans", []))
    hard_reject = director_plan.get("material_verdict") == "reject" or not effective_spans
    if args.render and not hard_reject:
        for variant in director_plan.get("variants", []):
            if not variant.get("source_segments"):
                continue
            variant_outdir = outdir / variant.get("id", safe_slug(variant.get("name", "variant")))
            variant_outdir.mkdir(parents=True, exist_ok=True)
            rendered.append(render_variant(material_video, variant, variant_outdir))

    payload = {
        "title": title,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "material_video": str(material_video),
        "example_video": str(example_video) if example_video else "",
        "rule_route": rule_route,
        "llm": {
            "enabled": llm.get("enabled"),
            "used": llm.get("used"),
            "model": llm.get("model"),
            "base_url": llm.get("base_url"),
            "reason": llm.get("reason"),
        },
        "revision_llm": {
            "enabled": revision_llm.get("enabled"),
            "used": revision_llm.get("used"),
            "model": revision_llm.get("model"),
            "base_url": revision_llm.get("base_url"),
            "reason": revision_llm.get("reason"),
        },
        "plan_source": plan_source,
        "material_visual_scan": compact_visual_scan(material_visual),
        "material_frame_cache": compact_frame_cache(material_frame_cache),
        "example_visual_scan": compact_visual_scan(example_visual),
        "example_frame_cache": compact_frame_cache(example_frame_cache),
        "group_vision": {
            "enabled": use_group_vision,
            "material_group_summary": compact_group_summary((group_pipeline or {}).get("material_group_summary")),
            "example_group_summary": compact_group_summary((group_pipeline or {}).get("example_group_summary")),
            "material_timeline": compact_timeline((group_pipeline or {}).get("material_timeline")),
            "example_timeline": compact_timeline((group_pipeline or {}).get("example_timeline")),
            "alignment": compact_group_alignment((group_pipeline or {}).get("group_alignment")),
        },
        "director_plan": director_plan,
        "effective_usable_spans": effective_spans,
        "rendered_variants": rendered,
        "render_requested": bool(args.render),
        "render_skipped_reason": "material_rejected_or_no_usable_spans" if args.render and hard_reject else "",
    }
    payload["quality_checks"] = quality_check(material_report, director_plan, rendered, material_visual)
    manifest, report = write_report(outdir, payload)
    print(json.dumps({
        "ok": True,
        "outdir": str(outdir),
        "manifest": manifest,
        "report": report,
        "route": director_plan.get("route"),
        "route_label": director_plan.get("route_label"),
        "plan_source": plan_source,
        "rendered": [item.get("output_video") for item in rendered],
        "quality_checks": payload["quality_checks"],
    }, ensure_ascii=False, indent=2))
