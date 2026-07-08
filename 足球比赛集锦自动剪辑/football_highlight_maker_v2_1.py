#!/usr/bin/env python3
import argparse
import ast
import base64
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

DEFAULT_BASE_URL = "https://gpt-agent.cc/v1"
DEFAULT_MODEL = "kimi-k2.5"
PROMPT_VERSION = "football-v2.1-cache-json-20260426"
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ENV_PATH = SCRIPT_DIR / ".env"
DEFAULT_OUTPUT_ROOT = SCRIPT_DIR / "runs"
DEFAULT_SINGLE_OUTDIR = DEFAULT_OUTPUT_ROOT / "single"
DEFAULT_BATCH_OUTDIR = DEFAULT_OUTPUT_ROOT / "batch"
DEFAULT_CACHE_DIR = SCRIPT_DIR / "cache" / "v2_1"
DEFAULT_LOCAL_FFMPEG_DIR = Path(r"C:\ffmpeg\bin")
_BINARY_CACHE = {}


def configure_stdio():
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


configure_stdio()


def resolve_binary_path(name):
    candidates = []
    override = os.getenv(f"FOOTBALL_HIGHLIGHT_{name.upper()}_BIN")
    if override:
        candidates.append(Path(override))
    ffmpeg_dir = os.getenv("FOOTBALL_HIGHLIGHT_FFMPEG_DIR")
    if ffmpeg_dir:
        candidates.extend([Path(ffmpeg_dir) / f"{name}.exe", Path(ffmpeg_dir) / name])
    candidates.extend([DEFAULT_LOCAL_FFMPEG_DIR / f"{name}.exe", DEFAULT_LOCAL_FFMPEG_DIR / name])
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    probe_names = [name]
    if os.name == "nt":
        probe_names.append(f"{name}.exe")
    for probe_name in probe_names:
        resolved = shutil.which(probe_name)
        if resolved:
            return resolved
    raise SystemExit(
        f"Missing required binary: {name}. Set FOOTBALL_HIGHLIGHT_{name.upper()}_BIN "
        f"or FOOTBALL_HIGHLIGHT_FFMPEG_DIR, or install ffmpeg/ffprobe."
    )


def tool_cmd(name):
    if name not in _BINARY_CACHE:
        _BINARY_CACHE[name] = resolve_binary_path(name)
    return _BINARY_CACHE[name]


def run(cmd, check=True, capture=True):
    print("$ " + " ".join(map(str, cmd)), flush=True)
    process = subprocess.run(
        cmd,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if check and process.returncode:
        raise RuntimeError((process.stdout or "") + "\n" + (process.stderr or ""))
    return process


def envfile(path=None):
    values = {}
    if path is None:
        path = os.getenv("FOOTBALL_HIGHLIGHT_ENV_FILE") or DEFAULT_ENV_PATH
    env_path = Path(path)
    if env_path.exists():
        for line in env_path.read_text(errors="ignore").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def stable_hash(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def video_fingerprint(video):
    path = Path(video)
    stat = path.stat()
    return {
        "path": str(path.resolve()),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def cache_path(cache_dir, key_obj):
    return Path(cache_dir) / (stable_hash(key_obj) + ".json")


def cache_get(cache_dir, key_obj, enabled=True):
    if not enabled:
        return None
    path = cache_path(cache_dir, key_obj)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as error:
        print(f"Cache read failed {path.name}: {error}", flush=True)
        return None


def cache_put(cache_dir, key_obj, data, enabled=True):
    if not enabled:
        return
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_path(cache_dir, key_obj)
    temp_path = path.with_suffix(".tmp")
    payload = {
        "cache_key": key_obj,
        "created_at": time.time(),
        "data": data,
    }
    temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(path)


def cached_compute(cache_dir, key_obj, func, enabled=True):
    hit = cache_get(cache_dir, key_obj, enabled)
    if hit is not None:
        print(f"Cache hit: {key_obj.get('kind', 'unknown')}", flush=True)
        return hit["data"]
    data = func()
    cache_put(cache_dir, key_obj, data, enabled)
    return data


def duration(video):
    return float(
        run([
            tool_cmd("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            video,
        ]).stdout.strip()
    )


def audio_scores(video, fingerprint, cache_dir, use_cache=True, sample_rate=16000, window=1.0):
    def compute():
        print("Audio pass: loudness curve", flush=True)
        process = subprocess.run(
            [
                tool_cmd("ffmpeg"),
                "-v",
                "error",
                "-i",
                video,
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                "-f",
                "s16le",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if process.returncode:
            raise RuntimeError(process.stderr.decode(errors="ignore"))
        data = process.stdout
        bytes_per_window = int(sample_rate * window) * 2
        values = []
        for offset in range(0, len(data) - bytes_per_window + 1, bytes_per_window):
            chunk = data[offset : offset + bytes_per_window]
            count = len(chunk) // 2
            samples = struct.unpack("<" + "h" * count, chunk)
            values.append(math.sqrt(sum(value * value for value in samples) / count) / 32768.0)
        if not values:
            return []
        low = statistics.quantiles(values, n=10)[0] if len(values) >= 10 else min(values)
        high = max(values)
        return [
            {
                "time": index * window,
                "score": 0 if high <= low else max(0, min(10, (value - low) / (high - low) * 10)),
                "rms": value,
            }
            for index, value in enumerate(values)
        ]

    key = {
        "kind": "audio_scores",
        "version": 1,
        "video": fingerprint,
        "sample_rate": sample_rate,
        "window": window,
    }
    return cached_compute(cache_dir, key, compute, use_cache)


def scene_times(video, fingerprint, cache_dir, use_cache=True, threshold="0.14"):
    def compute():
        print("Video pass: scene-change curve", flush=True)
        process = run(
            [
                tool_cmd("ffmpeg"),
                "-hide_banner",
                "-i",
                video,
                "-vf",
                f"select='gt(scene,{threshold})',showinfo",
                "-an",
                "-f",
                "null",
                "-",
            ],
            check=False,
        )
        text = (process.stderr or "") + "\n" + (process.stdout or "")
        return sorted(
            set(round(float(match.group(1)), 2) for match in re.finditer(r"pts_time:([0-9.]+)", text))
        )

    key = {
        "kind": "scene_times",
        "version": 1,
        "video": fingerprint,
        "threshold": threshold,
    }
    return cached_compute(cache_dir, key, compute, use_cache)


def extract_frame(video, timestamp, output, width=512, force=False):
    output = Path(output)
    if not force and output.exists() and output.stat().st_size > 0:
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    run([
        tool_cmd("ffmpeg"),
        "-y",
        "-v",
        "error",
        "-ss",
        f"{timestamp:.2f}",
        "-i",
        video,
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-1",
        str(output),
    ])


def image_item(path):
    encoded = base64.b64encode(Path(path).read_bytes()).decode()
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded}}


def balanced_array(source):
    start = source.find("[")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    quote = ""
    for index, char in enumerate(source[start:], start):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                in_string = False
        else:
            if char in ('"', "'"):
                in_string = True
                quote = char
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    return source[start : index + 1]
    return None


def safe_parse_array(text):
    raw = (text or "").strip().replace("\ufeff", "")
    sources = [match.group(1).strip() for match in re.finditer(r"```(?:json)?\s*(.*?)```", raw, re.I | re.S)]
    sources.append(raw)
    errors = []
    for source in sources:
        array_text = balanced_array(source)
        if not array_text:
            continue
        fixed = (
            array_text.replace("“", '"')
            .replace("”", '"')
            .replace("‘", "'")
            .replace("’", "'")
        )
        fixed = re.sub(r",\s*([\]}])", r"\1", fixed)
        variants = [
            fixed,
            re.sub(
                r"\btrue\b",
                "True",
                re.sub(
                    r"\bfalse\b",
                    "False",
                    re.sub(r"\bnull\b", "None", fixed, flags=re.I),
                    flags=re.I,
                ),
                flags=re.I,
            ),
        ]
        for candidate in variants:
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, list):
                    return parsed, None
            except Exception as error:
                errors.append(str(error))
            try:
                parsed = ast.literal_eval(candidate)
                if isinstance(parsed, list):
                    return parsed, None
            except Exception as error:
                errors.append(str(error))
    return [], "; ".join(errors[-3:]) or "no JSON array found"


def chat_cached(base_url, api_key, model, content, cache_dir, cache_key, use_cache=True, max_tokens=2200, timeout=180):
    hit = cache_get(cache_dir, cache_key, use_cache)
    if hit is not None:
        print(f"API cache hit: {cache_key.get('stage')}", flush=True)
        return hit["data"].get("text", ""), True

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": max_tokens,
    }
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
    )

    last_error = ""
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read().decode())
            text = data["choices"][0]["message"]["content"]
            cache_put(cache_dir, cache_key, {"text": text}, use_cache)
            return text, False
        except Exception as error:
            last_error = str(error)
            print(f"Model retry {attempt + 1}/3: {last_error}", flush=True)
            time.sleep(3 + attempt * 3)

    print(f"Model call failed permanently: {last_error}", flush=True)
    cache_put(cache_dir, {**cache_key, "failed": True}, {"text": "", "error": last_error}, use_cache)
    return "", False


def scan_visual(video, fingerprint, video_duration, outdir, base_url, api_key, model, cache_dir, use_cache=True, interval=4, batch_size=20, force_frames=False):
    if not api_key:
        print("Visual scan: skipped API scoring, using audio/scene-only candidates", flush=True)
        return []
    scan_dir = Path(outdir) / "scan_frames"
    scan_dir.mkdir(parents=True, exist_ok=True)
    times = [
        round(index * interval, 2)
        for index in range(0, int(video_duration // interval) + 1)
        if index * interval < video_duration - 1
    ]
    items = []
    print(f"Visual scan: {len(times)} frames every {interval}s", flush=True)
    for index, timestamp in enumerate(times, 1):
        frame = scan_dir / f"scan_{index:04d}_{int(timestamp)}.jpg"
        extract_frame(video, timestamp, frame, 512, force_frames)
        items.append({"id": index, "time": timestamp, "file": str(frame)})

    results = []
    for start in range(0, len(items), batch_size):
        chunk = items[start : start + batch_size]
        prompt = (
            "Score soccer highlight potential for each frame. Favor clear shot, goal, save, "
            "celebration, penalty-box attack, bicycle/volley, close replay, scoreboard change, "
            "crowd/player reaction. Return JSON array only: "
            '[{"id":1,"score":0-10,"event":"short","reason":"short"}].'
        )
        content = [{"type": "text", "text": prompt}]
        for item in chunk:
            content.append({"type": "text", "text": f"Frame id={item['id']} time={item['time']:.1f}s"})
            content.append(image_item(item["file"]))
        cache_key = {
            "kind": "api",
            "stage": "visual_scan",
            "prompt_version": PROMPT_VERSION,
            "video": fingerprint,
            "model": model,
            "interval": interval,
            "batch": [{"id": item["id"], "time": item["time"]} for item in chunk],
        }
        text, from_cache = chat_cached(base_url, api_key, model, content, cache_dir, cache_key, use_cache, 2200)
        parsed, error = safe_parse_array(text)
        if error:
            print(f"JSON warning visual_scan batch {start // batch_size + 1}: {error}", flush=True)
        by_id = {
            int(item.get("id")): item
            for item in parsed
            if isinstance(item, dict) and str(item.get("id", "")).isdigit()
        }
        for item in chunk:
            model_item = by_id.get(item["id"], {})
            item["visual_scan_score"] = float(model_item.get("score", 0) or 0)
            item["event"] = model_item.get("event", "")
            item["reason"] = model_item.get("reason", "")
            results.append(item)
        print(f"Visual scan batch {start // batch_size + 1}: done" + (" cache" if from_cache else ""), flush=True)
    return results


def peaks(audio, min_gap=8, limit=40):
    candidates = []
    for index in range(2, len(audio) - 2):
        if audio[index]["score"] >= audio[index - 1]["score"] and audio[index]["score"] >= audio[index + 1]["score"]:
            candidates.append((audio[index]["score"], audio[index]["time"]))
    candidates.sort(reverse=True)
    picked = []
    for score, timestamp in candidates:
        if all(abs(timestamp - item[1]) >= min_gap for item in picked):
            picked.append((score, timestamp))
        if len(picked) >= limit:
            break
    return picked


def build_candidates(video_duration, audio, scenes, scan, clip_len=10, max_candidates=64):
    audio_by_second = {int(item["time"]): item["score"] for item in audio}
    seeds = []
    for score, timestamp in peaks(audio, 8, 45):
        seeds.append({"time": timestamp, "audio": score, "visual": 0, "source": "audio"})
    for item in sorted(scan, key=lambda value: value.get("visual_scan_score", 0), reverse=True)[:45]:
        seeds.append(
            {
                "time": item["time"],
                "audio": audio_by_second.get(int(item["time"]), 0),
                "visual": item.get("visual_scan_score", 0),
                "source": "visual_scan",
                "event": item.get("event", ""),
            }
        )
    for timestamp in scenes:
        audio_score = max(audio_by_second.get(int(timestamp) + delta, 0) for delta in range(-2, 3))
        if audio_score >= 4:
            seeds.append({"time": timestamp, "audio": audio_score, "visual": 0, "source": "scene"})

    seeds.sort(
        key=lambda item: item.get("visual", 0) * 0.55
        + item.get("audio", 0) * 0.35
        + (1 if item["source"] == "scene" else 0),
        reverse=True,
    )
    candidates = []
    for seed in seeds:
        timestamp = seed["time"]
        start = max(0, min(timestamp - clip_len * 0.45, video_duration - clip_len))
        end = min(video_duration, start + clip_len)
        center = (start + end) / 2
        if any(abs(center - candidate["center"]) < clip_len * 0.7 for candidate in candidates):
            continue
        scene_score = min(10, sum(1 for scene in scenes if start <= scene <= end) * 2.0)
        candidates.append(
            {
                "id": len(candidates) + 1,
                "start": round(start, 2),
                "end": round(end, 2),
                "center": center,
                "seed_time": round(timestamp, 2),
                "source": seed["source"],
                "audio_score": round(seed.get("audio", 0), 2),
                "scan_visual_score": round(seed.get("visual", 0), 2),
                "scene_score": round(scene_score, 2),
                "seed_event": seed.get("event", ""),
            }
        )
        if len(candidates) >= max_candidates:
            break
    return candidates


def heuristic_rank_candidates(candidates):
    for candidate in candidates:
        source = candidate.get("source", "")
        audio_score = float(candidate.get("audio_score", 0) or 0)
        scan_score = float(candidate.get("scan_visual_score", 0) or 0)
        scene_score = float(candidate.get("scene_score", 0) or 0)
        visual_score = min(
            10.0,
            scan_score * 0.85 + scene_score * 0.55 + (0.8 if source == "scene" else 0.0),
        )
        action_score = min(
            10.0,
            audio_score * 0.95 + scene_score * 0.35 + (0.6 if source == "audio" else 0.0),
        )
        seed_event = candidate.get("seed_event", "")
        candidate["visual_score"] = round(visual_score, 2)
        candidate["action_score"] = round(action_score, 2)
        candidate["events"] = [seed_event] if seed_event else []
        candidate["best_moment"] = seed_event or f"{candidate['start']:.1f}-{candidate['end']:.1f}s"
        candidate["reason"] = seed_event or f"source={source}, audio={audio_score:.1f}, scene={scene_score:.1f}"
        candidate["total_score"] = round(
            min(
                10.0,
                visual_score * 0.35
                + action_score * 0.35
                + audio_score * 0.20
                + scene_score * 0.10
                + (0.35 if source == "scene" else 0.0),
            ),
            2,
        )
    return sorted(candidates, key=lambda item: item["total_score"], reverse=True)


def fine_score(video, fingerprint, candidates, outdir, base_url, api_key, model, cache_dir, use_cache=True, batch_size=8, frames_per_candidate=8, force_frames=False):
    if not api_key:
        print("Fine scoring: skipped API scoring, using local heuristic ranking", flush=True)
        return heuristic_rank_candidates(candidates)
    frames_dir = Path(outdir) / "candidate_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for candidate in candidates:
        candidate["frames"] = []
        for index in range(frames_per_candidate):
            timestamp = candidate["start"] + (candidate["end"] - candidate["start"]) * (index + 0.5) / frames_per_candidate
            frame = frames_dir / f"cand_{candidate['id']:03d}_{index + 1}.jpg"
            extract_frame(video, timestamp, frame, 640, force_frames)
            candidate["frames"].append(str(frame))

    all_results = []
    for start in range(0, len(candidates), batch_size):
        chunk = candidates[start : start + batch_size]
        prompt = (
            "You are ranking soccer highlight video clips for an exciting 60-second montage. "
            "Score each candidate 0-10 from the image sequence. Strongly favor actual goals, shots, "
            "saves, headers, bicycle kicks/volleys, penalty-box danger, celebrations, scoreboard changes, "
            "and replays. Penalize static midfield, pre-match graphics, low-action crowd shots. "
            "Return JSON array only: "
            '[{"id":1,"visual_score":0-10,"action_score":0-10,"events":["goal"],'
            '"best_moment":"short","recommended_start_shift":-2,"reason":"short"}].'
        )
        content = [{"type": "text", "text": prompt}]
        for candidate in chunk:
            content.append(
                {
                    "type": "text",
                    "text": (
                        f"Candidate {candidate['id']} time {candidate['start']:.1f}-{candidate['end']:.1f}s "
                        f"source={candidate['source']} audio={candidate['audio_score']} "
                        f"scan_visual={candidate['scan_visual_score']} scene={candidate['scene_score']} "
                        f"seed_event={candidate.get('seed_event', '')}. Frames in time order:"
                    ),
                }
            )
            for frame in candidate["frames"]:
                content.append(image_item(frame))
        cache_key = {
            "kind": "api",
            "stage": "fine_score",
            "prompt_version": PROMPT_VERSION,
            "video": fingerprint,
            "model": model,
            "frames_per_candidate": frames_per_candidate,
            "batch": [
                {
                    "id": candidate["id"],
                    "start": candidate["start"],
                    "end": candidate["end"],
                    "source": candidate["source"],
                }
                for candidate in chunk
            ],
        }
        text, from_cache = chat_cached(base_url, api_key, model, content, cache_dir, cache_key, use_cache, 3000)
        parsed, error = safe_parse_array(text)
        if error:
            print(f"JSON warning fine_score batch {start // batch_size + 1}: {error}", flush=True)
        all_results.extend(parsed)
        print(f"Fine visual batch {start // batch_size + 1}: done" + (" cache" if from_cache else ""), flush=True)

    by_id = {
        int(item.get("id")): item
        for item in all_results
        if isinstance(item, dict) and str(item.get("id", "")).isdigit()
    }
    for candidate in candidates:
        model_item = by_id.get(candidate["id"], {})
        visual_score = float(model_item.get("visual_score", 0) or 0)
        action_score = float(model_item.get("action_score", 0) or 0)
        candidate["visual_score"] = round(max(0, min(10, visual_score)), 2)
        candidate["action_score"] = round(max(0, min(10, action_score)), 2)
        candidate["events"] = model_item.get("events", [])
        candidate["best_moment"] = model_item.get("best_moment", "")
        candidate["reason"] = model_item.get("reason", "")
        old_duration = candidate["end"] - candidate["start"]
        try:
            shift = max(-2, min(2, float(model_item.get("recommended_start_shift", 0) or 0)))
            candidate["start"] = round(max(0, candidate["start"] + shift), 2)
            candidate["end"] = round(candidate["start"] + old_duration, 2)
        except Exception:
            pass
        candidate["total_score"] = round(
            candidate["visual_score"] * 0.40
            + candidate["action_score"] * 0.25
            + candidate["audio_score"] * 0.20
            + candidate["scan_visual_score"] * 0.10
            + candidate["scene_score"] * 0.05,
            2,
        )
    return sorted(candidates, key=lambda item: item["total_score"], reverse=True)


def select_clips(ranked, target=60):
    selected = []
    total = 0
    for candidate in ranked:
        if any(not (candidate["end"] <= item["start"] or candidate["start"] >= item["end"]) for item in selected):
            continue
        duration = min(candidate["end"] - candidate["start"], target - total)
        if duration < 4:
            break
        clip = dict(candidate)
        clip["duration"] = round(duration, 2)
        clip["end"] = round(clip["start"] + duration, 2)
        selected.append(clip)
        total += duration
        if total >= target - 0.5:
            break
    selected.sort(key=lambda item: item["start"])
    return selected


def make_video(video, selected, outdir, name):
    outdir = Path(outdir)
    clips_dir = outdir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, clip in enumerate(selected, 1):
        path = clips_dir / f"clip_{index:02d}.mp4"
        run([
            tool_cmd("ffmpeg"),
            "-y",
            "-ss",
            f"{clip['start']:.2f}",
            "-i",
            video,
            "-t",
            f"{clip['duration']:.2f}",
            "-vf",
            "scale=1280:-2,fps=30,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(path),
        ])
        paths.append(path)
    concat = outdir / "concat.txt"
    concat.write_text("".join(f"file '{path.as_posix()}'\n" for path in paths))
    final = outdir / name
    run([tool_cmd("ffmpeg"), "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(final)])
    return str(final)


def main():
    parser = argparse.ArgumentParser(description="Football highlight maker V2.1: cached API + tolerant JSON + resumable frames")
    parser.add_argument("video")
    parser.add_argument("--duration", type=float, default=60)
    parser.add_argument("--clip-length", type=float, default=10)
    parser.add_argument("--scan-interval", type=float, default=4)
    parser.add_argument("--max-candidates", type=int, default=56)
    parser.add_argument("--outdir", default=str(DEFAULT_SINGLE_OUTDIR))
    parser.add_argument("--output-name", default="final_highlight_v2_1.mp4")
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--api-key")
    parser.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR))
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--force-frames", action="store_true")
    args = parser.parse_args()

    env = envfile()
    api_key = args.api_key or os.getenv("YOUTUBE_SHORTS_OPENAI_API_KEY") or env.get("YOUTUBE_SHORTS_OPENAI_API_KEY")
    api_key = api_key.strip() if api_key else ""
    base_url = args.base_url or env.get("YOUTUBE_SHORTS_OPENAI_BASE_URL") or DEFAULT_BASE_URL
    model = args.model or env.get("YOUTUBE_SHORTS_MODEL_NAME") or DEFAULT_MODEL
    ai_enabled = bool(api_key)
    if not ai_enabled:
        print("No API key found; continuing with local-only ranking", flush=True)

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    use_cache = not args.no_cache
    cache_dir = Path(args.cache_dir)
    if use_cache:
        cache_dir.mkdir(parents=True, exist_ok=True)
    video_path = str(Path(args.video).expanduser().resolve())
    args.video = video_path
    args.outdir = str(outdir)
    args.cache_dir = str(cache_dir)
    fingerprint = video_fingerprint(video_path)
    video_duration = duration(video_path)
    print(f"Duration {video_duration:.2f}s", flush=True)
    print(f"Cache: {cache_dir} enabled={use_cache}", flush=True)

    audio = audio_scores(video_path, fingerprint, cache_dir, use_cache)
    scenes = scene_times(video_path, fingerprint, cache_dir, use_cache)
    scan = scan_visual(
        video_path,
        fingerprint,
        video_duration,
        outdir,
        base_url,
        api_key,
        model,
        cache_dir,
        use_cache,
        args.scan_interval,
        20,
        args.force_frames,
    )
    candidates = build_candidates(video_duration, audio, scenes, scan, args.clip_length, args.max_candidates)
    print(f"Candidates {len(candidates)}", flush=True)
    ranked = fine_score(
        video_path,
        fingerprint,
        candidates,
        outdir,
        base_url,
        api_key,
        model,
        cache_dir,
        use_cache,
        8,
        8,
        args.force_frames,
    )
    selected = select_clips(ranked, args.duration)
    final = make_video(video_path, selected, outdir, args.output_name)
    report = {
        "version": "2.1",
        "prompt_version": PROMPT_VERSION,
        "video": video_path,
        "video_fingerprint": fingerprint,
        "duration": video_duration,
        "settings": vars(args),
        "model": model,
        "ai_enabled": ai_enabled,
        "cache_enabled": use_cache,
        "scene_count": len(scenes),
        "scan_count": len(scan),
        "candidate_count": len(candidates),
        "ranked_candidates": ranked,
        "selected": selected,
        "final": final,
    }
    (outdir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("SELECTED:", flush=True)
    for clip in selected:
        print(
            json.dumps(
                {
                    "start": clip["start"],
                    "end": clip["end"],
                    "score": clip["total_score"],
                    "events": clip.get("events", []),
                    "reason": clip.get("reason", ""),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    print("DONE:", final, flush=True)


if __name__ == "__main__":
    main()
