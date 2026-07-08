import argparse
import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_LOCAL_FFMPEG_DIR = Path(r"C:\ffmpeg\bin")
DEFAULT_COSYVOICE_PYTHON = Path(r"E:\CV\CosyVoice-fast-new\CosyVoice-fast\py312\python.exe")
COSYVOICE_TTS_SCRIPT = SCRIPT_DIR / "cosyvoice_tts.py"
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
    override = os.getenv(f"REPLICA_{name.upper()}_BIN")
    if override:
        candidates.append(Path(override))
    ffmpeg_dir = os.getenv("REPLICA_FFMPEG_DIR")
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
        f"Missing required binary: {name}. Set REPLICA_{name.upper()}_BIN "
        f"or REPLICA_FFMPEG_DIR, or install ffmpeg/ffprobe."
    )


def tool_cmd(name):
    if name not in _BINARY_CACHE:
        _BINARY_CACHE[name] = resolve_binary_path(name)
    return _BINARY_CACHE[name]


def ffmpeg_filter_path(path):
    value = Path(path).resolve().as_posix()
    if re.match(r"^[A-Za-z]:", value):
        value = value[0] + r"\:" + value[2:]
    return value.replace("'", r"\'")


def run(cmd, check=True):
    p = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p.stdout, p.stderr, p.returncode


def safe_name(s):
    s = re.sub(r'[^\w\-\u4e00-\u9fff]+', '_', s, flags=re.UNICODE).strip('_')
    return s[:80] or 'clip'


def ensure_dir(p):
    Path(p).mkdir(parents=True, exist_ok=True)


def seconds_to_srt_time(sec):
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(lines, outpath):
    parts = []
    for i, item in enumerate(lines, 1):
        parts.append(str(i))
        parts.append(f"{seconds_to_srt_time(item['start'])} --> {seconds_to_srt_time(item['end'])}")
        parts.append(item['text'])
        parts.append('')
    Path(outpath).write_text('\n'.join(parts), encoding='utf-8')


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def parse_clock_to_seconds(mm, ss):
    return int(mm) * 60 + int(ss)


def extract_timerange(text):
    if not text:
        return None
    m = re.search(r'(\d{2}):(\d{2})\s*-\s*(\d{2}):(\d{2})', text)
    if not m:
        return None
    sm, ss, em, es = m.groups()
    start = parse_clock_to_seconds(sm, ss)
    end = parse_clock_to_seconds(em, es)
    if end <= start:
        return None
    return {'start': start, 'end': end}


def infer_story_bucket(text):
    raw = (text or '').replace(' ', '')
    if '钩子' in raw:
        return 'hook'
    if '环境' in raw or '开场' in raw:
        return 'intro'
    if '首次尝试' in raw or '初次尝试' in raw or '原始形态' in raw:
        return 'attempt'
    if '失败' in raw or '受阻' in raw:
        return 'failure'
    if '改装' in raw or '变量变化' in raw:
        return 'modify'
    if '再次挑战' in raw or '重新上场' in raw:
        return 'retry'
    if '高潮' in raw or '通关' in raw or '结果' in raw:
        return 'climax'
    if '收尾' in raw or '收束' in raw or '彩蛋' in raw:
        return 'ending'
    return 'misc'


def pick_output_segments_from_timeline(edit_timeline):
    segments = []
    for row in edit_timeline:
        m = re.match(r'^(\d\d):(\d\d)-(\d\d):(\d\d)\s*\|\s*(.*)$', row.strip())
        if not m:
            continue
        sm, ss, em, es, desc = m.groups()
        start = parse_clock_to_seconds(sm, ss)
        end = parse_clock_to_seconds(em, es)
        label = desc.split('：', 1)[0].split(':', 1)[0].strip()
        duration = max(1, end - start)
        segments.append({
            'timeline_start': start,
            'timeline_end': end,
            'duration': duration,
            'desc': desc,
            'label': label,
            'bucket': infer_story_bucket(label or desc),
        })
    return segments


def parse_time_value(value):
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or '').strip()
    if not text:
        return None
    if re.fullmatch(r'\d+(?:\.\d+)?', text):
        return float(text)
    m = re.fullmatch(r'(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.\d+)?', text)
    if not m:
        return None
    hh, mm, ss = m.groups()
    hours = int(hh or 0)
    minutes = int(mm or 0)
    seconds = int(ss or 0)
    return float(hours * 3600 + minutes * 60 + seconds)


def normalize_story_spans(items):
    normalized = []
    for item in items or []:
        start = parse_time_value(item.get('start'))
        end = parse_time_value(item.get('end'))
        if start is None or end is None or end <= start:
            continue
        normalized.append({
            'start': start,
            'end': end,
            'label': item.get('label', ''),
            'reason': item.get('reason', ''),
        })
    return normalized


def overlap_range(start, end, span):
    overlap_start = max(start, span['start'])
    overlap_end = min(end, span['end'])
    if overlap_end <= overlap_start:
        return None
    return {'start': overlap_start, 'end': overlap_end}


def longest_allowed_slice(start, end, allowed_spans=None, excluded_spans=None):
    pieces = [{'start': float(start), 'end': float(end)}]
    if allowed_spans:
        allowed_pieces = []
        for piece in pieces:
            for span in allowed_spans:
                overlap = overlap_range(piece['start'], piece['end'], span)
                if overlap:
                    allowed_pieces.append(overlap)
        pieces = allowed_pieces
    if excluded_spans:
        trimmed = []
        for piece in pieces:
            queue = [piece]
            for exclusion in excluded_spans:
                next_queue = []
                for part in queue:
                    overlap = overlap_range(part['start'], part['end'], exclusion)
                    if not overlap:
                        next_queue.append(part)
                        continue
                    if part['start'] < overlap['start']:
                        next_queue.append({'start': part['start'], 'end': overlap['start']})
                    if overlap['end'] < part['end']:
                        next_queue.append({'start': overlap['end'], 'end': part['end']})
                queue = next_queue
            trimmed.extend(queue)
        pieces = trimmed
    usable = [piece for piece in pieces if piece['end'] - piece['start'] >= 1.0]
    if not usable:
        return None
    usable.sort(key=lambda item: (item['end'] - item['start']), reverse=True)
    return usable[0]


def clean_voiceover_text(text):
    cleaned = str(text or '').strip()
    cleaned = re.sub(r'^\s*(?:[【\[].*?[】\]]\s*)+', '', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned)
    return cleaned.strip()


def split_subtitle_chunks(text, max_chars_per_line=18, max_lines=2):
    max_chars = max(8, int(max_chars_per_line) * max(1, int(max_lines)))
    cleaned = clean_voiceover_text(text)
    if not cleaned:
        return []
    parts = [part.strip() for part in re.split(r'(?<=[，。！？；：…])', cleaned) if part.strip()]
    if not parts:
        parts = [cleaned]
    chunks = []
    current = ''
    for part in parts:
        if not current:
            current = part
            continue
        if len(current) + len(part) <= max_chars:
            current += part
            continue
        chunks.append(current)
        current = part
    if current:
        chunks.append(current)
    wrapped = []
    for chunk in chunks:
        if len(chunk) <= max_chars:
            wrapped.append(chunk)
            continue
        cursor = 0
        while cursor < len(chunk):
            wrapped.append(chunk[cursor:cursor + max_chars])
            cursor += max_chars
    return wrapped or [cleaned[:max_chars]]


def build_subtitles_from_voiceover(voiceover_script_cn, output_segments=None, subtitle_style=None, total_duration=252):
    if not voiceover_script_cn:
        voiceover_script_cn = ['这是自动生成的复刻成片测试稿。']
    subtitle_style = subtitle_style or {}
    max_chars_per_line = subtitle_style.get('max_chars_per_line', 18)
    max_lines = subtitle_style.get('max_lines', 2)
    if output_segments:
        durations = [max(1, float(item.get('duration', 1))) for item in output_segments]
    else:
        chunk = total_duration / max(1, len(voiceover_script_cn))
        durations = [chunk for _ in voiceover_script_cn]
    lines = []
    cur = 0.0
    for index, raw_text in enumerate(voiceover_script_cn):
        duration = durations[index] if index < len(durations) else durations[-1]
        segment_start = cur
        segment_end = cur + duration
        chunks = split_subtitle_chunks(raw_text, max_chars_per_line=max_chars_per_line, max_lines=max_lines)
        if not chunks:
            cur = segment_end
            continue
        chunk_duration = duration / max(1, len(chunks))
        chunk_start = segment_start
        for chunk_index, chunk_text in enumerate(chunks):
            chunk_end = segment_end if chunk_index == len(chunks) - 1 else chunk_start + chunk_duration
            lines.append({'start': chunk_start, 'end': chunk_end, 'text': chunk_text})
            chunk_start = chunk_end
        cur = segment_end
    return lines


def build_subtitles_from_voiceover(voiceover_script_cn, output_segments=None, subtitle_style=None, total_duration=252):
    if not voiceover_script_cn:
        voiceover_script_cn = ['自动生成测试字幕。']
    subtitle_style = subtitle_style or {}
    max_chars_per_line = subtitle_style.get('max_chars_per_line', 18)
    max_lines = subtitle_style.get('max_lines', 2)
    cleaned_lines = [clean_voiceover_text(text) for text in voiceover_script_cn]
    cleaned_lines = [line for line in cleaned_lines if line]
    if not cleaned_lines:
        cleaned_lines = ['自动生成测试字幕。']
    segment_defs = []
    if output_segments:
        for item in output_segments:
            start = item.get('timeline_start')
            end = item.get('timeline_end')
            if start is None or end is None:
                duration = max(1, float(item.get('duration', 1)))
                start = segment_defs[-1]['end'] if segment_defs else 0.0
                end = start + duration
            else:
                start = float(start)
                end = float(end)
            if end <= start:
                continue
            segment_defs.append({'start': start, 'end': end})
        if segment_defs:
            cleaned_lines = cleaned_lines[:len(segment_defs)]
    if not segment_defs:
        chunk = total_duration / max(1, len(cleaned_lines))
        cursor = 0.0
        for _ in cleaned_lines:
            segment_defs.append({'start': cursor, 'end': cursor + chunk})
            cursor += chunk
    lines = []
    for index, raw_text in enumerate(cleaned_lines):
        if index >= len(segment_defs):
            break
        segment_start = float(segment_defs[index]['start'])
        segment_end = float(segment_defs[index]['end'])
        duration = max(0.4, segment_end - segment_start)
        chunks = split_subtitle_chunks(raw_text, max_chars_per_line=max_chars_per_line, max_lines=max_lines)
        if not chunks:
            continue
        chunk_duration = duration / max(1, len(chunks))
        chunk_start = segment_start
        for chunk_index, chunk_text in enumerate(chunks):
            chunk_end = segment_end if chunk_index == len(chunks) - 1 else min(segment_end, chunk_start + chunk_duration)
            lines.append({'start': chunk_start, 'end': chunk_end, 'text': chunk_text})
            chunk_start = chunk_end
    return lines


def build_material_range_map(structure_mapping, allowed_spans=None, excluded_spans=None):
    ranges = {}
    for item in structure_mapping or []:
        material_part = item.get('material_part', '')
        timerange = extract_timerange(material_part)
        if not timerange:
            continue
        usable = longest_allowed_slice(
            timerange['start'],
            timerange['end'],
            allowed_spans=allowed_spans,
            excluded_spans=excluded_spans,
        )
        if not usable:
            continue
        bucket = infer_story_bucket(item.get('example_part', ''))
        ranges.setdefault(bucket, []).append({
            'start': usable['start'],
            'end': usable['end'],
            'material_part': material_part,
            'example_part': item.get('example_part', ''),
            'use_strategy': item.get('use_strategy', ''),
        })
    for items in ranges.values():
        items.sort(key=lambda row: row['start'])
    return ranges


def clamp_duration(start, end, desired):
    span = max(1, end - start)
    return max(1, min(int(desired), span))


def slice_range(source, desired_duration, mode='start'):
    duration = clamp_duration(source['start'], source['end'], desired_duration)
    span = source['end'] - source['start']
    if mode == 'end':
        clip_start = max(source['start'], source['end'] - duration)
    elif mode == 'center':
        clip_start = source['start'] + max(0, (span - duration) // 2)
    else:
        clip_start = source['start']
    clip_end = min(source['end'], clip_start + duration)
    if clip_end - clip_start < duration:
        clip_start = max(source['start'], clip_end - duration)
    return clip_start, clip_end


def choose_source_for_segment(segment, range_map, usage_counts):
    bucket = segment.get('bucket') or 'misc'
    desc = segment.get('desc', '')
    desired_duration = segment.get('duration', 1)

    if bucket == 'hook':
        candidates = range_map.get('failure') or range_map.get('climax') or range_map.get('intro') or []
        mode = 'end'
        source_bucket = 'failure' if range_map.get('failure') else 'climax'
    elif bucket == 'intro':
        candidates = range_map.get('intro') or []
        mode = 'start'
        source_bucket = 'intro'
    elif bucket == 'attempt':
        candidates = range_map.get('attempt') or range_map.get('intro') or []
        mode = 'start'
        source_bucket = 'attempt'
    elif bucket == 'failure':
        candidates = range_map.get('failure') or []
        mode = 'end' if ('定格' in desc or usage_counts.get('failure', 0) > 0) else 'start'
        source_bucket = 'failure'
    elif bucket == 'modify':
        candidates = range_map.get('modify') or []
        mode = 'end' if '对比' in desc else 'start'
        source_bucket = 'modify'
    elif bucket == 'retry':
        candidates = range_map.get('retry') or range_map.get('attempt') or []
        mode = 'center'
        source_bucket = 'retry'
    elif bucket == 'climax':
        candidates = range_map.get('climax') or range_map.get('retry') or []
        mode = 'end'
        source_bucket = 'climax'
    elif bucket == 'ending':
        candidates = range_map.get('ending') or range_map.get('climax') or []
        mode = 'end' if '彩蛋' in desc else 'start'
        source_bucket = 'ending'
    else:
        candidates = range_map.get('intro') or []
        mode = 'start'
        source_bucket = 'misc'

    if not candidates:
        return None

    bucket_count = usage_counts.get(bucket, 0)
    candidate_index = min(bucket_count, len(candidates) - 1)
    chosen = candidates[candidate_index]
    clip_start, clip_end = slice_range(chosen, desired_duration, mode=mode)
    usage_counts[bucket] = bucket_count + 1
    return {
        'timeline_start': segment['timeline_start'],
        'timeline_end': segment['timeline_end'],
        'duration': max(1, clip_end - clip_start),
        'desc': segment['desc'],
        'label': segment.get('label', ''),
        'bucket': bucket,
        'source_bucket': source_bucket,
        'source_start': clip_start,
        'source_end': clip_end,
        'source_material_part': chosen.get('material_part', ''),
        'source_strategy': chosen.get('use_strategy', ''),
    }


def plan_material_segments(match):
    output_segments = pick_output_segments_from_timeline(match.get('edit_timeline', []))
    if not output_segments:
        return []
    allowed_spans = normalize_story_spans(match.get('material_main_story_spans', []))
    excluded_spans = normalize_story_spans(match.get('excluded_spans', []))
    range_map = build_material_range_map(
        match.get('structure_mapping', []),
        allowed_spans=allowed_spans,
        excluded_spans=excluded_spans,
    )
    usage_counts = {}
    planned = []
    for segment in output_segments:
        chosen = choose_source_for_segment(segment, range_map, usage_counts)
        if chosen:
            planned.append(chosen)
    return planned


def make_concat_clips(material_video, segments, clips_dir):
    ensure_dir(clips_dir)
    clip_paths = []
    for i, seg in enumerate(segments, 1):
        out = Path(clips_dir) / f'clip_{i:02d}.mp4'
        source_start = seg.get('source_start', seg.get('start', 0))
        source_end = seg.get('source_end', seg.get('end', source_start + seg.get('duration', 1)))
        dur = max(1, source_end - source_start)
        filter_graph = (
            '[0:v]scale=720:1280:force_original_aspect_ratio=increase,'
            'gblur=sigma=20,crop=720:1280[bg];'
            '[0:v]scale=720:1280:force_original_aspect_ratio=decrease[fg];'
            '[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]'
        )
        cmd = [
            tool_cmd('ffmpeg'), '-y', '-ss', str(source_start), '-i', material_video,
            '-t', str(dur), '-filter_complex', filter_graph, '-map', '[v]',
            '-r', '30', '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', str(out)
        ]
        run(cmd)
        clip_paths.append(str(out.resolve()))
    return clip_paths


def write_concat_file(clip_paths, path):
    concat_path = Path(path)
    lines = []
    for clip in clip_paths:
        clip_path = Path(clip)
        if not clip_path.is_absolute():
            clip_path = clip_path.resolve()
        lines.append(f"file '{clip_path.as_posix()}'")
    concat_path.write_text('\n'.join(lines), encoding='utf-8')


def render_silent_video(concat_txt, out_video):
    cmd = [tool_cmd('ffmpeg'), '-y', '-f', 'concat', '-safe', '0', '-i', concat_txt, '-c', 'copy', out_video]
    run(cmd)


def render_tts_audio_with_espeak(voiceover_script_cn, out_wav):
    text = ' '.join(voiceover_script_cn).strip()
    if not text:
        text = '这是自动生成的复刻成片测试稿。'
    temp_txt = Path(out_wav).with_suffix('.txt')
    temp_txt.write_text(text, encoding='utf-8')
    cosyvoice_python = Path(os.getenv('COSYVOICE_PYTHON', str(DEFAULT_COSYVOICE_PYTHON)))
    if os.getenv('COSYVOICE_DISABLE', '').strip() not in ('1', 'true', 'yes'):
        if cosyvoice_python.exists() and COSYVOICE_TTS_SCRIPT.exists():
            cosyvoice_cmd = [
                str(cosyvoice_python),
                str(COSYVOICE_TTS_SCRIPT),
                '--text',
                text,
                '--out-wav',
                str(out_wav),
            ]
            if os.getenv('COSYVOICE_SERVICE_URL', '').strip():
                cosyvoice_cmd.extend(['--service-url', os.getenv('COSYVOICE_SERVICE_URL').strip()])
            if os.getenv('COSYVOICE_PROMPT_WAV', '').strip():
                cosyvoice_cmd.extend(['--prompt-wav', os.getenv('COSYVOICE_PROMPT_WAV').strip()])
            if os.getenv('COSYVOICE_PROMPT_TEXT', '').strip():
                cosyvoice_cmd.extend(['--prompt-text', os.getenv('COSYVOICE_PROMPT_TEXT').strip()])
            try:
                out, err, code = run(cosyvoice_cmd, check=False)
                if code == 0 and Path(out_wav).exists() and Path(out_wav).stat().st_size > 0:
                    info = {}
                    for line in (out or '').splitlines()[::-1]:
                        line = line.strip()
                        if line.startswith('{') and line.endswith('}'):
                            try:
                                info = json.loads(line)
                                break
                            except Exception:
                                pass
                    return {
                        'engine': 'cosyvoice',
                        'text_file': str(temp_txt),
                        'python': str(cosyvoice_python),
                        'service_url': os.getenv('COSYVOICE_SERVICE_URL', 'http://127.0.0.1:50000'),
                        'detail': info,
                    }
                cosyvoice_error = (err or out or '').strip()[-800:]
            except Exception as exc:
                cosyvoice_error = str(exc)
        else:
            cosyvoice_error = 'cosyvoice_python_or_bridge_missing'
    else:
        cosyvoice_error = 'disabled_by_COSYVOICE_DISABLE'
    espeak_cmd = shutil.which('espeak') or shutil.which('espeak.exe')
    if espeak_cmd:
        cmd = [espeak_cmd, '-v', 'zh', '-s', '165', '-f', str(temp_txt), '-w', out_wav]
        run(cmd)
        return {'engine': 'espeak', 'text_file': str(temp_txt), 'cosyvoice_error': cosyvoice_error}
    powershell = shutil.which('powershell.exe') or shutil.which('pwsh.exe')
    if not powershell and os.name == 'nt':
        known_shells = [
            Path(r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'),
            Path(r'C:\Windows\Sysnative\WindowsPowerShell\v1.0\powershell.exe'),
            Path(r'C:\Program Files\PowerShell\7\pwsh.exe'),
            Path(r'C:\Program Files\PowerShell\6\pwsh.exe'),
        ]
        for candidate in known_shells:
            if candidate.exists():
                powershell = str(candidate)
                break
    last_tts_error = None
    if powershell:
        out_path = str(Path(out_wav).resolve())
        script = f"""
Add-Type -AssemblyName System.Speech
$text = @'
{text}
'@
$outWav = '{out_path}'
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$zhVoice = $synth.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Culture.Name -like 'zh*' }} | Select-Object -First 1
if ($zhVoice) {{
    $synth.SelectVoice($zhVoice.VoiceInfo.Name)
}}
$synth.Rate = 0
$synth.Volume = 100
$synth.SetOutputToWaveFile($outWav)
$synth.Speak($text)
$synth.Dispose()
"""
        try:
            encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
            run([powershell, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded])
            if Path(out_wav).exists() and Path(out_wav).stat().st_size > 0:
                return {'engine': 'windows_sapi', 'text_file': str(temp_txt), 'shell': powershell, 'cosyvoice_error': cosyvoice_error}
        except Exception as exc:
            last_tts_error = str(exc)
    # Minimal fallback: create a silent WAV so the rest of the render chain still works.
    import wave
    duration_sec = max(4, min(300, len(text) // 6))
    with wave.open(str(out_wav), 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b'\x00\x00' * 16000 * duration_sec)
    info = {'engine': 'silent_fallback', 'text_file': str(temp_txt), 'reason': 'espeak_not_found'}
    if cosyvoice_error:
        info['cosyvoice_error'] = cosyvoice_error
    if last_tts_error:
        info['tts_error'] = last_tts_error
    elif not powershell and os.name == 'nt':
        info['reason'] = 'powershell_not_found'
    return info


def mux_with_audio_and_subs(silent_video, wav_audio, srt_file, out_video):
    vf = (
        f"subtitles='{ffmpeg_filter_path(srt_file)}':"
        "force_style='Fontsize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        "BorderStyle=3,Outline=2,Shadow=0,Alignment=2'"
    )
    cmd = [
        tool_cmd('ffmpeg'), '-y', '-i', silent_video, '-i', wav_audio,
        '-vf', vf,
        '-af', 'apad',
        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23',
        '-c:a', 'aac', '-b:a', '128k', '-shortest', out_video
    ]
    run(cmd)


def main():
    ap = argparse.ArgumentParser(description='Dual replicate render MVP')
    ap.add_argument('--dual-package', required=True)
    ap.add_argument('--material-video', required=True)
    ap.add_argument('--outdir', required=True)
    args = ap.parse_args()

    pkg = load_json(args.dual_package)
    match = pkg.get('match_result', {})
    title = pkg.get('title', '自动成片')
    outdir = Path(args.outdir)
    ensure_dir(outdir)
    work = outdir / 'work'
    ensure_dir(work)

    voiceover_script_cn = match.get('voiceover_script_cn', [])
    subtitle_style = match.get('subtitle_style', {})
    segments = plan_material_segments(match)
    if not segments:
        segments = [
            {'source_start': 0, 'source_end': 15, 'duration': 15, 'desc': 'hook'},
            {'source_start': 120, 'source_end': 160, 'duration': 40, 'desc': 'middle'},
            {'source_start': 600, 'source_end': 660, 'duration': 60, 'desc': 'climax'},
            {'source_start': 800, 'source_end': 840, 'duration': 40, 'desc': 'ending'},
        ]

    total_duration = sum(max(1, int(seg.get('duration', 1))) for seg in segments)
    subtitle_lines = build_subtitles_from_voiceover(
        voiceover_script_cn,
        output_segments=segments,
        subtitle_style=subtitle_style,
        total_duration=total_duration,
    )
    srt_file = outdir / 'auto_subtitles.srt'
    write_srt(subtitle_lines, srt_file)

    clips_dir = work / 'clips'
    clip_paths = make_concat_clips(args.material_video, segments, clips_dir)
    concat_txt = work / 'concat.txt'
    write_concat_file(clip_paths, concat_txt)

    silent_video = outdir / 'silent_compilation.mp4'
    render_silent_video(str(concat_txt), str(silent_video))

    wav_audio = outdir / 'tts_espeak.wav'
    tts_info = render_tts_audio_with_espeak(voiceover_script_cn, str(wav_audio))

    final_video = outdir / f"{safe_name(title)}_auto_render.mp4"
    mux_with_audio_and_subs(str(silent_video), str(wav_audio), str(srt_file), str(final_video))

    manifest = {
        'title': title,
        'dual_package': args.dual_package,
        'material_video': args.material_video,
        'segments_used': segments,
        'files': {
            'srt': str(srt_file),
            'silent_video': str(silent_video),
            'tts_audio': str(wav_audio),
            'final_video': str(final_video),
        },
        'tts': tts_info,
        'notes': [
            '这是自动出成片 MVP：基于双视频结果自动抽取素材、生成 espeak 配音、烧录字幕、导出成片。',
            '片段选择已优先按双视频分析里的结构映射和素材时间段来抽取，不再直接拿成片时间轴当素材时间轴。',
            '如果双视频匹配结果提供了主线可用区间/排除区间，渲染器会优先遵守这些边界，减少抽到副线素材的概率。',
            '字幕会先清理内部标签和时间码，再按段落时长拆短句，避免大段文字长期压画面。',
            '当前为最小可用版，重点是打通成片链路，不追求最终质感。',
        ]
    }
    (outdir / 'render_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
