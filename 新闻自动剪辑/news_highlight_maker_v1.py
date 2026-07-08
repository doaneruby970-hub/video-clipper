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
PROMPT_VERSION = "news-v2-story-plan-packaged-20260429"
STORY_PLAN_VERSION = "news-v3-source-title-20260429"
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ENV_PATH = SCRIPT_DIR / ".env"
DEFAULT_OUTPUT_ROOT = SCRIPT_DIR / "runs"
DEFAULT_SINGLE_OUTDIR = DEFAULT_OUTPUT_ROOT / "single"
DEFAULT_CACHE_DIR = SCRIPT_DIR / "cache" / "v1"
DEFAULT_LOCAL_FFMPEG_DIR = Path(r"C:\ffmpeg\bin")
_BINARY_CACHE = {}

NEWS_KEYWORD_PATTERNS = [
    (r"\b(breaking|developing|latest|exclusive|just in)\b", 3.0, "breaking"),
    (r"\b(says|said|announced|confirmed|warned|ordered|declared|vowed)\b", 2.2, "statement"),
    (r"\b(police|sheriff|officer|bodycam|dashcam|suspect|arrest|charged|court)\b", 2.5, "law_enforcement"),
    (r"\b(crash|collision|fire|wildfire|storm|tornado|flood|earthquake|evacuation)\b", 2.6, "incident"),
    (r"\b(shooting|killed|injured|missing|rescued|victim)\b", 2.8, "casualty"),
    (r"\b(white house|congress|senate|governor|mayor|president|minister)\b", 2.4, "government"),
    (r"\b(vote|election|lawsuit|ruling|judge|policy|bill)\b", 2.1, "civics"),
    (r"\b(injury|trade|fired|manager|coach|return|highlights|final)\b", 1.8, "sports_news"),
    (r"\b(live|press conference|briefing|update|statement)\b", 2.3, "live_context"),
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


def resolve_binary_path(name):
    candidates = []
    override = os.getenv(f"NEWS_HIGHLIGHT_{name.upper()}_BIN")
    if override:
        candidates.append(Path(override))
    ffmpeg_dir = os.getenv("NEWS_HIGHLIGHT_FFMPEG_DIR")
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
        f"Missing required binary: {name}. Set NEWS_HIGHLIGHT_{name.upper()}_BIN "
        f"or NEWS_HIGHLIGHT_FFMPEG_DIR, or install ffmpeg/ffprobe."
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
        path = os.getenv("NEWS_HIGHLIGHT_ENV_FILE") or DEFAULT_ENV_PATH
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


def normalize_text(text):
    return re.sub(r"\s+", " ", (text or "").strip())


def transcript_keyword_score(text):
    normalized = normalize_text(text).lower()
    if not normalized:
        return 0.0, []
    score = min(2.0, len(normalized) / 120.0)
    tags = []
    for pattern, weight, tag in NEWS_KEYWORD_PATTERNS:
        if re.search(pattern, normalized, re.I):
            score += weight
            tags.append(tag)
    if re.search(r"\b\d{1,3}(?:,\d{3})*\b", normalized):
        score += 0.5
        tags.append("numbers")
    if ":" in normalized or "\"" in normalized or "'" in normalized:
        score += 0.35
    return round(min(score, 10.0), 2), sorted(set(tags))


def speech_segments(video, fingerprint, cache_dir, use_cache=True):
    whisper_model_name = os.getenv("NEWS_HIGHLIGHT_WHISPER_MODEL", "small")
    whisper_device = os.getenv("NEWS_HIGHLIGHT_WHISPER_DEVICE", "cpu")
    whisper_compute_type = os.getenv("NEWS_HIGHLIGHT_WHISPER_COMPUTE_TYPE", "int8")

    def compute():
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            print("faster_whisper not installed; continuing without transcript guidance", flush=True)
            return []

        print(
            f"Transcript pass: faster-whisper model={whisper_model_name} device={whisper_device} compute={whisper_compute_type}",
            flush=True,
        )
        model = WhisperModel(whisper_model_name, device=whisper_device, compute_type=whisper_compute_type)
        segments, _ = model.transcribe(
            video,
            vad_filter=True,
            condition_on_previous_text=False,
            beam_size=5,
        )
        results = []
        for index, segment in enumerate(segments, 1):
            text = normalize_text(segment.text)
            if not text:
                continue
            score, tags = transcript_keyword_score(text)
            results.append(
                {
                    "id": index,
                    "start": round(float(segment.start), 2),
                    "end": round(float(segment.end), 2),
                    "text": text,
                    "score": score,
                    "tags": tags,
                }
            )
        print(f"Transcript segments: {len(results)}", flush=True)
        return results

    key = {
        "kind": "speech_segments",
        "version": 1,
        "video": fingerprint,
        "whisper_model_name": whisper_model_name,
        "whisper_device": whisper_device,
        "whisper_compute_type": whisper_compute_type,
    }
    return cached_compute(cache_dir, key, compute, use_cache)


def transcript_window(segments, start, end, slack=1.25, max_segments=3, max_chars=280):
    selected = []
    for segment in segments:
        if segment["end"] < start - slack or segment["start"] > end + slack:
            continue
        selected.append(segment)
        if len(selected) >= max_segments:
            break
    if not selected:
        return "", 0.0, []
    text = " ".join(segment["text"] for segment in selected)
    if len(text) > max_chars:
        text = text[: max_chars - 3].rstrip() + "..."
    score = max(segment["score"] for segment in selected)
    tags = sorted({tag for segment in selected for tag in segment.get("tags", [])})
    return text, round(score, 2), tags


def transcript_excerpt_for_planning(segments, max_chars=7000):
    pieces = []
    for segment in segments:
        text = normalize_text(segment.get("text", ""))
        if not text:
            continue
        pieces.append(f"[{segment['start']:.1f}-{segment['end']:.1f}] {text}")
        if sum(len(piece) for piece in pieces) >= max_chars:
            break
    return "\n".join(pieces)[:max_chars]


def source_title_from_path(video):
    title = Path(video).stem
    title = re.sub(r"\s*\[[^\]]+\]\s*$", "", title).strip()
    return title or "News Update"


def default_story_plan(source_title):
    return {
        "title": source_title or "News Update",
        "summary": "",
        "roles": [
            {"role": "opener", "goal": "state the main news clearly", "keywords": []},
            {"role": "background", "goal": "explain the key context", "keywords": []},
            {"role": "evidence", "goal": "show supporting facts or visuals", "keywords": []},
            {"role": "impact", "goal": "explain what it changes", "keywords": []},
            {"role": "closer", "goal": "end with consequence or next step", "keywords": []},
        ],
    }


def story_plan(speech, fingerprint, base_url, api_key, model, cache_dir, use_cache=True, source_title=""):
    transcript = transcript_excerpt_for_planning(speech)
    if not transcript:
        return default_story_plan(source_title)
    if not api_key:
        print("Story plan: skipped API scoring, using local fallback", flush=True)
        return default_story_plan(source_title)

    prompt = (
        "Create a concise edit plan for a 60-90 second news summary video from this transcript. "
        "Use the source title as a spelling and entity-name hint when it conflicts with the transcript. "
        "Return JSON object only with keys: title, summary, roles. "
        "title must be <=70 characters. roles must contain exactly five items with role values "
        "opener, background, evidence, impact, closer. Each role item needs goal and keywords array. "
        "Choose keywords that are likely to appear in the transcript for that role."
    )
    content = [
        {"type": "text", "text": prompt},
        {"type": "text", "text": f"Source title: {source_title or 'Unknown'}"},
        {"type": "text", "text": transcript},
    ]
    cache_key = {
        "kind": "api",
        "stage": "story_plan",
        "prompt_version": STORY_PLAN_VERSION,
        "video": fingerprint,
        "model": model,
        "source_title": source_title,
        "transcript_hash": stable_hash(transcript),
    }
    text, from_cache = chat_cached(base_url, api_key, model, content, cache_dir, cache_key, use_cache, 1800)
    try:
        raw = text.strip()
        object_text = raw[raw.find("{") : raw.rfind("}") + 1]
        parsed = json.loads(object_text)
        if isinstance(parsed, dict):
            roles = parsed.get("roles") if isinstance(parsed.get("roles"), list) else []
            parsed["roles"] = roles[:5]
            print("Story plan:" + (" cache" if from_cache else ""), parsed.get("title", ""), flush=True)
            return parsed
    except Exception as error:
        print(f"Story plan parse warning: {error}", flush=True)
    return default_story_plan(source_title)


def scan_visual(video, fingerprint, video_duration, outdir, base_url, api_key, model, cache_dir, use_cache=True, interval=4, batch_size=20, force_frames=False):
    if not api_key:
        print("Visual scan: skipped API scoring, using transcript/audio candidates only", flush=True)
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
            "Score news clip potential for each frame. Favor clear anchor desk shots, lower-thirds, "
            "press conferences, field reporters, emergency scenes, bodycam or dashcam footage, "
            "subject close-ups, visible headlines, maps, documents, and frames that make the story understandable. "
            "Penalize intro cards, ads, generic logos, black frames, and repetitive studio wide shots. Return JSON array only: "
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


def build_candidates(video_duration, audio, scenes, scan, speech, clip_len=12, max_candidates=64):
    audio_by_second = {int(item["time"]): item["score"] for item in audio}
    seeds = []
    for score, timestamp in peaks(audio, 8, 30):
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
    for segment in sorted(speech, key=lambda value: value.get("score", 0), reverse=True)[:45]:
        midpoint = round((segment["start"] + segment["end"]) / 2, 2)
        seeds.append(
            {
                "time": midpoint,
                "audio": audio_by_second.get(int(midpoint), 0),
                "visual": 0,
                "source": "speech",
                "event": ",".join(segment.get("tags", [])),
                "transcript_score": segment.get("score", 0),
                "transcript_excerpt": segment.get("text", ""),
            }
        )
    for timestamp in scenes:
        audio_score = max(audio_by_second.get(int(timestamp) + delta, 0) for delta in range(-2, 3))
        if audio_score >= 3:
            seeds.append({"time": timestamp, "audio": audio_score, "visual": 0, "source": "scene"})

    seeds.sort(
        key=lambda item: item.get("visual", 0) * 0.35
        + item.get("audio", 0) * 0.15
        + item.get("transcript_score", 0) * 0.45
        + (0.5 if item["source"] == "scene" else 0),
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
        transcript_excerpt, transcript_score, transcript_tags = transcript_window(speech, start, end)
        if not transcript_excerpt and seed.get("transcript_excerpt"):
            transcript_excerpt = seed["transcript_excerpt"]
            transcript_score = round(float(seed.get("transcript_score", 0) or 0), 2)
            transcript_tags = [tag for tag in seed.get("event", "").split(",") if tag]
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
                "transcript_score": transcript_score,
                "transcript_excerpt": transcript_excerpt,
                "transcript_tags": transcript_tags,
            }
        )
        if len(candidates) >= max_candidates:
            break
    return candidates


def heuristic_rank_candidates(candidates):
    for candidate in candidates:
        transcript_score = float(candidate.get("transcript_score", 0) or 0)
        audio_score = float(candidate.get("audio_score", 0) or 0)
        scene_score = float(candidate.get("scene_score", 0) or 0)
        scan_score = float(candidate.get("scan_visual_score", 0) or 0)
        source = candidate.get("source", "")
        transcript_excerpt = normalize_text(candidate.get("transcript_excerpt", ""))
        visual_score = min(
            10.0,
            scan_score * 0.9 + scene_score * 0.45 + (0.75 if source == "scene" else 0.0),
        )
        info_score = min(
            10.0,
            transcript_score * 1.15
            + (0.9 if transcript_excerpt else 0.0)
            + (0.55 if source == "speech" else 0.0),
        )
        events = sorted(
            {
                event
                for event in (candidate.get("events", []) or [])
                + (candidate.get("transcript_tags", []) or [])
                + ([candidate.get("seed_event")] if candidate.get("seed_event") else [])
                if event
            }
        )
        candidate["visual_score"] = round(visual_score, 2)
        candidate["info_score"] = round(info_score, 2)
        candidate["events"] = events
        candidate["best_moment"] = transcript_excerpt[:100]
        candidate["reason"] = transcript_excerpt or candidate.get("seed_event", "") or f"source={source}"
        candidate["total_score"] = round(
            min(
                10.0,
                info_score * 0.40
                + visual_score * 0.20
                + transcript_score * 0.20
                + audio_score * 0.10
                + scene_score * 0.10
                + (0.45 if source == "speech" else 0.0),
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
            "You are ranking news highlight clips for a concise 45-second summary video. "
            "Score each candidate 0-10 from the image sequence. Strongly favor clips with clear story context, "
            "recognizable subjects, press conferences, field footage, active scenes, lower-thirds, maps, documents, "
            "or moments that visually support an important spoken update. Penalize generic studio banter, static logos, "
            "ads, idle wide shots, and repetitive footage that adds no new information. "
            "Use event labels from this set when possible: anchor, field_footage, press_conference, lower_third, "
            "breaking_news_graphic, interview, incident_scene, crowd_reaction, document, map, emergency_response, sports_news. "
            "Return JSON array only: "
            '[{"id":1,"visual_score":0-10,"info_score":0-10,"events":["press_conference"],'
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
                        f"transcript_score={candidate.get('transcript_score', 0)} "
                        f"seed_event={candidate.get('seed_event', '')} "
                        f"transcript_excerpt={candidate.get('transcript_excerpt', '')!r}. Frames in time order:"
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
        info_score = float(model_item.get("info_score", 0) or 0)
        candidate["visual_score"] = round(max(0, min(10, visual_score)), 2)
        candidate["info_score"] = round(max(0, min(10, info_score)), 2)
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
            candidate["visual_score"] * 0.30
            + candidate["info_score"] * 0.30
            + candidate["transcript_score"] * 0.20
            + candidate["audio_score"] * 0.05
            + candidate["scan_visual_score"] * 0.10
            + candidate["scene_score"] * 0.05,
            2,
        )
    return sorted(candidates, key=lambda item: item["total_score"], reverse=True)


def candidate_event_set(candidate):
    events = set(candidate.get("events", []) or [])
    events.update(candidate.get("transcript_tags", []) or [])
    return events


def role_keywords(story, role):
    for item in story.get("roles", []) or []:
        if item.get("role") == role:
            return [normalize_text(keyword).lower() for keyword in item.get("keywords", []) if normalize_text(keyword)]
    return []


def role_keyword_bonus(candidate, keywords):
    if not keywords:
        return 0.0
    text = normalize_text(candidate.get("transcript_excerpt", "")).lower()
    hits = sum(1 for keyword in keywords if keyword and keyword in text)
    return min(1.2, hits * 0.4)


def candidate_role_score(candidate, role, video_duration, story=None):
    score = float(candidate.get("total_score", 0) or 0)
    progress = candidate.get("start", 0) / max(video_duration, 1)
    events = candidate_event_set(candidate)
    transcript_excerpt = normalize_text(candidate.get("transcript_excerpt", "")).lower()
    score += role_keyword_bonus(candidate, role_keywords(story or {}, role))

    if role == "opener":
        if progress <= 0.22:
            score += 1.0
        if "breaking_news_graphic" in events or "lower_third" in events:
            score += 0.7
        if any(token in transcript_excerpt for token in ["breaking", "fired", "announced", "update"]):
            score += 0.5
    elif role in ("body", "background", "evidence", "impact"):
        if 0.08 <= progress <= 0.82:
            score += 0.4
        if {"field_footage", "document", "interview", "press_conference"} & events:
            score += 0.6
        if len(transcript_excerpt) >= 40:
            score += 0.25
        if role == "background" and progress <= 0.45:
            score += 0.35
        if role == "evidence" and {"document", "map", "field_footage", "lower_third"} & events:
            score += 0.45
        if role == "impact" and progress >= 0.25:
            score += 0.35
    elif role == "closer":
        if progress >= 0.45:
            score += 0.8
        if {"document", "field_footage", "interview", "press_conference"} & events:
            score += 0.45
        if any(token in transcript_excerpt for token in ["because", "therefore", "future", "next", "decision"]):
            score += 0.3
    return round(score, 2)


def overlaps_selected(candidate, selected):
    return any(not (candidate["end"] <= item["start"] or candidate["start"] >= item["end"]) for item in selected)


def append_clip(selected, candidate, remaining, min_clip_duration):
    available = float(candidate["end"] - candidate["start"])
    duration = min(available, remaining)
    if duration < min_clip_duration:
        return 0.0
    clip = dict(candidate)
    clip["duration"] = round(duration, 2)
    clip["end"] = round(clip["start"] + duration, 2)
    selected.append(clip)
    return clip["duration"]


def mark_clip_role(clip, role):
    clip["story_role"] = role
    clip["role"] = role
    return clip


def select_best_for_role(pool, role, selected, used_ids, video_duration, story):
    for candidate in sorted(
        pool,
        key=lambda item: candidate_role_score(item, role, video_duration, story),
        reverse=True,
    ):
        if candidate["id"] in used_ids or overlaps_selected(candidate, selected):
            continue
        return candidate
    return None


def select_clips(ranked, target=60, min_score=4.0, video_duration=0.0, min_clip_duration=8.0, max_clips=6, story=None):
    eligible = [candidate for candidate in ranked if candidate.get("total_score", 0) >= min_score]
    if not eligible and ranked:
        fallback = dict(ranked[0])
        fallback["duration"] = round(fallback["end"] - fallback["start"], 2)
        return [fallback]

    selected = []
    used_ids = set()
    total = 0.0

    pools = {
        "opener": [candidate for candidate in eligible if candidate.get("start", 0) <= video_duration * 0.30],
        "background": [candidate for candidate in eligible if candidate.get("start", 0) <= video_duration * 0.55],
        "evidence": eligible,
        "impact": [candidate for candidate in eligible if candidate.get("start", 0) >= video_duration * 0.20],
        "closer": [candidate for candidate in eligible if candidate.get("start", 0) >= video_duration * 0.55],
    }

    role_sequence = ["opener", "background", "evidence", "impact", "closer"]
    for role in role_sequence:
        if len(selected) >= max_clips:
            break
        remaining = target - total
        if remaining < min_clip_duration:
            break
        candidate = select_best_for_role(pools.get(role, eligible), role, selected, used_ids, video_duration, story or {})
        if not candidate:
            continue
        added = append_clip(selected, candidate, remaining, min_clip_duration)
        if added:
            mark_clip_role(selected[-1], role)
            total += added
            used_ids.add(candidate["id"])

    body_pool = sorted(
        eligible,
        key=lambda item: candidate_role_score(item, "body", video_duration, story or {}),
        reverse=True,
    )

    if total < target - min_clip_duration:
        for candidate in body_pool:
            if candidate["id"] in used_ids or overlaps_selected(candidate, selected):
                continue
            if len(selected) >= max_clips:
                break
            remaining = target - total
            added = append_clip(selected, candidate, remaining, min_clip_duration)
            if added:
                mark_clip_role(selected[-1], "body")
                total += added
                used_ids.add(candidate["id"])
            if total >= target - min_clip_duration:
                break

    selected.sort(key=lambda item: item["start"])
    return selected


def total_selected_duration(selected):
    return round(sum(float(item.get("duration", 0) or 0) for item in selected), 2)


def ass_time(seconds):
    seconds = max(0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours:d}:{minutes:02d}:{secs:05.2f}"


def ass_escape(text):
    return normalize_text(text).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def write_packaging_ass(outdir, selected, title):
    path = Path(outdir) / "captions.ass"
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1280",
        "PlayResY: 720",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Title,Arial,36,&H00FFFFFF,&H000000FF,&H00000000,&H99000000,-1,0,0,0,100,100,0,0,1,2,1,7,28,28,24,1",
        "Style: Caption,Arial,34,&H00FFFFFF,&H000000FF,&H00000000,&HA0000000,-1,0,0,0,100,100,0,0,1,2,1,2,52,52,38,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    total = total_selected_duration(selected)
    if title:
        lines.append(
            f"Dialogue: 0,{ass_time(0)},{ass_time(min(total, 8))},Title,,0,0,0,,{{\\bord3\\shad1}}{ass_escape(title)}"
        )
    timeline = 0.0
    for clip in selected:
        text = clip.get("transcript_excerpt") or clip.get("reason") or ""
        if len(text) > 125:
            text = text[:122].rstrip() + "..."
        start = timeline
        end = timeline + float(clip.get("duration", 0) or 0)
        if text:
            lines.append(
                f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Caption,,0,0,0,,{ass_escape(text)}"
            )
        timeline = end
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def ffmpeg_filter_path(path):
    value = Path(path).resolve().as_posix()
    if re.match(r"^[A-Za-z]:", value):
        value = value[0] + r"\:" + value[2:]
    return value.replace("'", r"\'")


def make_video(video, selected, outdir, name, title="", burn_subtitles=True):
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
    rough = outdir / ("rough_" + name)
    run([tool_cmd("ffmpeg"), "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(rough)])
    final = outdir / name
    if burn_subtitles:
        ass_path = write_packaging_ass(outdir, selected, title)
        run([
            tool_cmd("ffmpeg"),
            "-y",
            "-i",
            str(rough),
            "-vf",
            f"subtitles={ffmpeg_filter_path(ass_path)}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(final),
        ])
    else:
        rough.replace(final)
    return str(final)


def main():
    parser = argparse.ArgumentParser(description="News highlight maker V1: transcript-weighted candidate search with cached API scoring")
    parser.add_argument("video")
    parser.add_argument("--duration", type=float, default=65)
    parser.add_argument("--clip-length", type=float, default=13)
    parser.add_argument("--scan-interval", type=float, default=5)
    parser.add_argument("--max-candidates", type=int, default=56)
    parser.add_argument("--outdir", default=str(DEFAULT_SINGLE_OUTDIR))
    parser.add_argument("--output-name", default="final_news_highlight_v1.mp4")
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--api-key")
    parser.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR))
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--force-frames", action="store_true")
    parser.add_argument("--min-score", type=float, default=4.0)
    parser.add_argument("--min-source-duration", type=float, default=120.0)
    parser.add_argument("--min-output-duration", type=float, default=60.0)
    parser.add_argument("--min-clip-duration", type=float, default=8.0)
    parser.add_argument("--max-clips", type=int, default=6)
    parser.add_argument("--no-story-plan", action="store_true")
    parser.add_argument("--no-burn-subtitles", action="store_true")
    parser.add_argument("--burn-subtitles", action="store_true")
    parser.add_argument("--title")
    args = parser.parse_args()

    env = envfile()
    api_key = args.api_key or os.getenv("YOUTUBE_SHORTS_OPENAI_API_KEY") or env.get("YOUTUBE_SHORTS_OPENAI_API_KEY")
    api_key = api_key.strip() if api_key else ""
    base_url = args.base_url or env.get("YOUTUBE_SHORTS_OPENAI_BASE_URL") or DEFAULT_BASE_URL
    model = args.model or env.get("YOUTUBE_SHORTS_MODEL_NAME") or DEFAULT_MODEL
    ai_enabled = bool(api_key)
    if not ai_enabled:
        print("No API key found; continuing with local-only ranking and default story plan", flush=True)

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
    if video_duration < args.min_source_duration:
        message = (
            f"Skip: source video too short for medium-form clipping "
            f"({video_duration:.2f}s < min_source_duration {args.min_source_duration:.2f}s)"
        )
        print(message, flush=True)
        report = {
            "version": "news-v1",
            "prompt_version": PROMPT_VERSION,
            "video": args.video,
            "video_fingerprint": fingerprint,
            "duration": video_duration,
            "settings": vars(args),
            "model": model,
            "ai_enabled": ai_enabled,
            "burn_subtitles": False,
            "cache_enabled": use_cache,
            "status": "skipped_short_source",
            "message": message,
        }
        (outdir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    audio = audio_scores(video_path, fingerprint, cache_dir, use_cache)
    scenes = scene_times(video_path, fingerprint, cache_dir, use_cache)
    speech = speech_segments(video_path, fingerprint, cache_dir, use_cache)
    source_title = source_title_from_path(video_path)
    plan = (
        {"title": args.title or source_title, "summary": "", "roles": []}
        if args.no_story_plan
        else story_plan(speech, fingerprint, base_url, api_key, model, cache_dir, use_cache, source_title)
    )
    if args.title:
        plan["title"] = args.title
    output_title = args.title or plan.get("title") or "News Update"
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
    candidates = build_candidates(video_duration, audio, scenes, scan, speech, args.clip_length, args.max_candidates)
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
    selected = select_clips(
        ranked,
        args.duration,
        args.min_score,
        video_duration,
        args.min_clip_duration,
        args.max_clips,
        plan,
    )
    selected_duration = total_selected_duration(selected)
    if selected_duration < args.min_output_duration:
        message = (
            f"Skip: not enough strong material selected for medium-form output "
            f"({selected_duration:.2f}s < min_output_duration {args.min_output_duration:.2f}s)"
        )
        print(message, flush=True)
        report = {
            "version": "news-v1",
            "prompt_version": PROMPT_VERSION,
            "video": args.video,
            "video_fingerprint": fingerprint,
            "duration": video_duration,
            "settings": vars(args),
            "model": model,
            "ai_enabled": ai_enabled,
            "cache_enabled": use_cache,
            "speech_count": len(speech),
            "scene_count": len(scenes),
            "scan_count": len(scan),
            "candidate_count": len(candidates),
            "ranked_candidates": ranked,
            "story_plan": plan,
            "title": output_title,
            "selected": selected,
            "selected_duration": selected_duration,
            "status": "skipped_short_output",
            "message": message,
        }
        (outdir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    burn_subtitles = args.burn_subtitles and not args.no_burn_subtitles
    final = make_video(video_path, selected, outdir, args.output_name, output_title, burn_subtitles)
    report = {
        "version": "news-v1",
        "prompt_version": PROMPT_VERSION,
        "video": video_path,
        "video_fingerprint": fingerprint,
        "duration": video_duration,
        "settings": vars(args),
        "model": model,
        "ai_enabled": ai_enabled,
        "burn_subtitles": burn_subtitles,
        "cache_enabled": use_cache,
        "speech_count": len(speech),
        "scene_count": len(scenes),
        "scan_count": len(scan),
        "candidate_count": len(candidates),
        "ranked_candidates": ranked,
        "story_plan": plan,
        "title": output_title,
        "selected": selected,
        "selected_duration": selected_duration,
        "status": "ok",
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
