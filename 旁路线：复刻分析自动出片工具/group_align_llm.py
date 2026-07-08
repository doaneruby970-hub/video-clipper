import argparse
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
                    "note": "LLM single-task lock for group_align_llm",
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


def call_llm_json(system, user, timeout=600):
    api_key = os.getenv("REPLICA_LLM_API_KEY", "").strip()
    base_url = os.getenv("REPLICA_LLM_BASE_URL", "").strip().rstrip("/")
    model = os.getenv("REPLICA_LLM_MODEL", "").strip()
    if not (api_key and base_url and model):
        return {"enabled": False, "used": False, "reason": "missing_llm_config"}
    body = {
        "model": model,
        "temperature": 0.2,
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


def align_timelines(example_timeline, material_timeline):
    system = (
        "你是双视频复刻总导演。"
        "你会根据例子视频时间轴和素材视频时间轴做结构对齐。"
        "必须只返回 JSON，不要输出解释。"
    )
    user = {
        "goal": "让素材视频尽量复刻例子视频的节奏和结构，但必须尊重素材真实内容，不要硬编。",
        "example_timeline": example_timeline,
        "material_timeline": material_timeline,
        "required_json_schema": {
            "overall_judgement": "字符串",
            "match_score": "0-100",
            "example_structure": [
                {"slot": "hook/setup/conflict/escalation/payoff/ending", "group_index": 1, "reason": "为什么归到这个槽位"}
            ],
            "material_candidate_slots": [
                {"slot": "hook/setup/conflict/escalation/payoff/ending", "group_index": 1, "reason": "为什么适合这个槽位"}
            ],
            "alignment": [
                {
                    "slot": "hook/setup/conflict/escalation/payoff/ending",
                    "example_group_index": 1,
                    "material_group_index": 1,
                    "match_status": "good/partial/missing",
                    "reason": "中文说明"
                }
            ],
            "usable_material_spans": [{"start_second": 0, "end_second": 30, "reason": "为什么可用"}],
            "excluded_material_spans": [{"start_second": 0, "end_second": 30, "reason": "为什么排除"}],
            "edit_plan_30s": ["中文步骤"],
            "edit_plan_45s": ["中文步骤"],
            "edit_plan_60s": ["中文步骤"],
            "voiceover_script_cn": ["中文逐段解说"],
            "risks": ["风险"],
        },
    }
    return call_llm_json(system, json.dumps(user, ensure_ascii=False))


def main():
    load_dotenv(os.getenv("REPLICA_ENV_FILE", str(DEFAULT_ENV_PATH)))
    parser = argparse.ArgumentParser(description="根据例子/素材组级时间轴做结构对齐")
    parser.add_argument("--example-timeline-json", required=True)
    parser.add_argument("--material-timeline-json", required=True)
    parser.add_argument("--out-json", required=True)
    args = parser.parse_args()

    example_timeline = json.loads(Path(args.example_timeline_json).read_text(encoding="utf-8"))
    material_timeline = json.loads(Path(args.material_timeline_json).read_text(encoding="utf-8"))
    result = align_timelines(example_timeline, material_timeline)
    out = Path(args.out_json)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "example_timeline_json": str(Path(args.example_timeline_json).resolve()),
        "material_timeline_json": str(Path(args.material_timeline_json).resolve()),
        "llm": {
            "enabled": result.get("enabled"),
            "used": result.get("used"),
            "model": result.get("model"),
            "base_url": result.get("base_url"),
            "reason": result.get("reason"),
        },
        "alignment_result": result.get("result", {}) if result.get("used") else {},
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "out_json": str(out), "used": payload["llm"]["used"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
