import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUNS_DIR = SCRIPT_DIR / "runs"
DEFAULT_ENV_PATH = SCRIPT_DIR / ".env"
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


def resolve_whisper_python():
    override = os.getenv("REPLICA_WHISPER_PYTHON", "").strip()
    if override:
        return override if Path(override).exists() else ""
    current = sys.executable
    return current if current and Path(current).exists() else ""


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
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\nSTDERR:\n{p.stderr}")
    return p.stdout, p.stderr, p.returncode


def ffprobe_json(video):
    out, _, _ = run([
        tool_cmd('ffprobe'), '-v', 'error', '-print_format', 'json',
        '-show_format', '-show_streams', video
    ])
    return json.loads(out)


def format_seconds(seconds):
    seconds = max(0, float(seconds))
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def safe_slug(name):
    name = re.sub(r'[^\w\-\u4e00-\u9fff]+', '-', name, flags=re.UNICODE)
    return name.strip('-')[:80] or 'video'


def extract_media_info(probe, video):
    fmt = probe.get('format', {})
    streams = probe.get('streams', [])
    video_stream = next((s for s in streams if s.get('codec_type') == 'video'), {})
    audio_stream = next((s for s in streams if s.get('codec_type') == 'audio'), {})
    duration = float(fmt.get('duration') or 0)
    size = int(fmt.get('size') or 0)
    width = int(video_stream.get('width') or 0)
    height = int(video_stream.get('height') or 0)
    fps = video_stream.get('r_frame_rate') or ''
    return {
        'path': video,
        'filename': os.path.basename(video),
        'duration_seconds': round(duration, 2),
        'duration_human': format_seconds(duration),
        'size_bytes': size,
        'size_mb': round(size / 1024 / 1024, 2),
        'video_codec': video_stream.get('codec_name'),
        'audio_codec': audio_stream.get('codec_name'),
        'has_audio': bool(audio_stream),
        'audio_channels': audio_stream.get('channels'),
        'audio_sample_rate': audio_stream.get('sample_rate'),
        'width': width,
        'height': height,
        'fps_raw': fps,
        'aspect_ratio': round(width / height, 3) if width and height else None,
        'orientation': 'vertical' if height > width else 'horizontal',
    }


def infer_category(path, filename, media_info):
    text = f"{path} {filename}".lower()
    rules = [
        ('lego_mechanical_challenge', ['lego', 'technic', 'car', 'slope', 'bridge', 'walk', 'challenge']),
        ('news_summary', ['news', 'breaking', 'report', 'headline']),
        ('movie_edit', ['movie', 'film', 'scene', 'trailer']),
        ('animation_clip', ['anime', 'animation', 'cartoon']),
    ]
    scores = {name: 0 for name, _ in rules}
    for name, words in rules:
        for w in words:
            if w in text:
                scores[name] += 1
    if media_info.get('orientation') == 'vertical':
        scores['lego_mechanical_challenge'] += 1
    best = max(scores.items(), key=lambda x: x[1])
    return {
        'predicted_category': best[0] if best[1] > 0 else 'generic_short_video',
        'rule_scores': scores
    }


def split_segments(duration, use_story_labels=False):
    if duration <= 45:
        count = 4
    elif duration <= 120:
        count = 5
    elif duration <= 240:
        count = 6
    else:
        count = 7
    seg_len = duration / count if count else duration
    names = ['开场钩子', '首次尝试', '受阻/失败', '改装/变量变化', '再次挑战', '高潮结果', '收尾']
    segments = []
    for i in range(count):
        start = round(i * seg_len, 2)
        end = round(duration if i == count - 1 else (i + 1) * seg_len, 2)
        if use_story_labels and i < len(names):
            label = names[i]
        else:
            label = f'段落{i+1}'
        segments.append({
            'index': i + 1,
            'label': label,
            'start': start,
            'end': end,
            'start_human': format_seconds(start),
            'end_human': format_seconds(end),
            'summary_hint': segment_hint(label)
        })
    return segments


def segment_hint(label):
    mapping = {
        '开场钩子': '用夸张障碍、奇特造型或结果预告抓住注意力。',
        '首次尝试': '展示原始形态上场，建立挑战目标。',
        '受阻/失败': '出现卡住、打滑、翻车、动力不足等问题。',
        '改装/变量变化': '更换轮胎、履带、底盘、重心或结构。',
        '再次挑战': '带着新方案重新验证，形成期待。',
        '高潮结果': '成功通过或出现最有冲击力的画面。',
        '收尾': '给结果、对比或留下一轮新挑战。',
    }
    return mapping.get(label, '围绕挑战进展推进叙事。')


def summarize_content(category, media_info, structure_meta=None):
    orientation = '竖屏短视频' if media_info['orientation'] == 'vertical' else '横屏视频'
    structure_meta = structure_meta or {}
    if category == 'lego_mechanical_challenge':
        if structure_meta.get('confidence') == 'low':
            return (
                f"这是一个{orientation}乐高/机械类视频，时长约 {media_info['duration_human']}。"
                "但当前自动分析无法确认它是不是一条完整、单一的“失败→改装→成功”挑战主线。"
                "文件名像窄桥闯关，转写内容却可能混入其他角色、副线或换题材片段，"
                "后续匹配和自动出片不能直接按整条素材套模板。"
            )
        return (
            f"这是一个{orientation}机械挑战/乐高科技类视频，时长约 {media_info['duration_human']}。"
            "核心吸引力通常来自障碍闯关、失败后改装、再次挑战和最终通过的过程。"
            "观众会关注结构是否合理、轮胎/履带是否足够抓地，以及挑战结果是否反转。"
        )
    return (
        f"这是一个{orientation}通用视频，时长约 {media_info['duration_human']}。"
        "第一版分析器会先用节奏、结构和可复刻性模板进行拆解。"
    )


def hook_points(category, media_info):
    common = [
        '开头是否在 3 秒内抛出挑战结果或极端障碍。',
        '中段是否有明显失败/受阻，制造悬念。',
        '后段是否通过改造、升级或策略变化完成反转。',
        '画面是否具备压迫感、细节感或解压感。',
    ]
    if category == 'lego_mechanical_challenge':
        common.extend([
            '机械结构的“能不能过”天然带来完播动力。',
            '履带、齿轮、轮胎碾压障碍物时有明显 ASMR/解压属性。',
            '失败→改装→成功 的升级流结构非常适合短视频传播。',
        ])
    return common


def replica_plan(category, media_info):
    base = {
        '素材与道具': [
            '主体模型或可替代物',
            '挑战障碍物',
            '纯净背景或桌面场景',
            '补充对比道具（失败版/升级版）',
        ],
        '场地': [
            '准备一块干净、受控、光线稳定的桌面区域',
            '背景尽量纯色，减少杂物分散注意力',
        ],
        '镜头': [
            '先拍全景交代挑战，再拍低机位近景强调压迫感',
            '对关键接触点拍特写，如轮胎、履带、障碍边缘',
        ],
        '节奏': [
            '前 3 秒必须抛出挑战钩子',
            '保留失败过程，但不要拖沓',
            '把升级前后对比做清楚',
        ],
        '解说': [
            '可采用比赛解说、吐槽、拟人化说明',
            '文案围绕“能不能过”“为什么失败”“改了什么”展开',
        ],
        '剪辑': [
            '失败镜头短促，成功镜头适当拉长',
            '加字幕强调升级点、结果点、对比点',
        ],
        '分发': [
            '优先短视频平台：TikTok / YouTube Shorts / 国内短视频平台',
            '标题突出极限挑战、奇特结构、最终结果',
        ]
    }
    if category == 'lego_mechanical_challenge':
        base['素材与道具'] = [
            '乐高机械组或兼容积木零件（电机、齿轮、履带、轮胎、轴）',
            '障碍材料：碎石、泡沫颗粒、斜坡板、窄桥、台阶',
            '用于失败/升级对比的不同轮胎或底盘结构',
            '可选：ASMR 感强的颗粒、石子、轻质泡沫',
        ]
        base['场地'].append('使用白色/灰色背景纸，让注意力聚焦在模型和障碍物上')
        base['镜头'].extend([
            '贴地微距机位让小模型看起来像重型机械',
            '升级后重复相同机位，便于做前后对比',
        ])
        base['节奏'].extend([
            '采用“炮灰车失败 → 改装 → 王者归来”三段式',
            '每次改装最好只改一个关键变量，方便观众理解',
        ])
        base['解说'].extend([
            '把小车拟人化，给它“选手”身份',
            '强调障碍物的难度和结构博弈，而不是只报结果',
        ])
    return base


def parse_silence(stderr_text, duration):
    starts = []
    ends = []
    for line in stderr_text.splitlines():
        if 'silence_start:' in line:
            try:
                starts.append(float(line.split('silence_start:')[1].strip().split()[0]))
            except Exception:
                pass
        elif 'silence_end:' in line:
            try:
                ends.append(float(line.split('silence_end:')[1].strip().split('|')[0].strip()))
            except Exception:
                pass
    total = 0.0
    pairs = min(len(starts), len(ends))
    intervals = []
    for i in range(pairs):
        s = starts[i]
        e = ends[i]
        if e >= s:
            total += e - s
            intervals.append({'start': round(s, 2), 'end': round(e, 2), 'duration': round(e - s, 2)})
    duration = max(0.0, float(duration or 0))
    non_silence = max(0.0, duration - total)
    return {
        'silence_total_seconds': round(total, 2),
        'non_silence_seconds': round(non_silence, 2),
        'non_silence_ratio': round(non_silence / duration, 3) if duration else 0,
        'silence_intervals_preview': intervals[:12],
    }


def build_fast_audio_windows(duration, clip_seconds=8.0, window_count=3):
    duration = max(0.0, float(duration or 0))
    if duration <= 0:
        return []
    clip_seconds = max(4.0, min(float(clip_seconds), 12.0))
    if duration <= clip_seconds:
        return [{'start': 0.0, 'end': duration}]
    window_count = max(1, int(window_count))
    max_start = max(0.0, duration - clip_seconds)
    if window_count == 1:
        positions = [0.0]
    else:
        positions = [max_start * (i / max(1, window_count - 1)) for i in range(window_count)]
    rows = []
    for start in positions:
        end = min(duration, start + clip_seconds)
        rows.append({'start': round(start, 2), 'end': round(end, 2)})
    return rows


def analyze_clip_volume(clip_path):
    _, err, _ = run([
        tool_cmd('ffmpeg'), '-hide_banner', '-i', clip_path,
        '-af', 'volumedetect', '-f', 'null', '-'
    ], check=False)
    mean_volume = None
    max_volume = None
    for line in (err or '').splitlines():
        if 'mean_volume:' in line:
            try:
                mean_volume = float(line.split('mean_volume:')[1].strip().split()[0])
            except Exception:
                pass
        if 'max_volume:' in line:
            try:
                max_volume = float(line.split('max_volume:')[1].strip().split()[0])
            except Exception:
                pass
    return {'mean_volume_db': mean_volume, 'max_volume_db': max_volume}


def transcribe_sample_clips(clip_paths):
    py = resolve_whisper_python()
    if not py or not os.path.exists(py):
        return {'available': False, 'reason': 'whisper_python_not_found', 'clips': []}
    model_name = os.getenv('REPLICA_FAST_WHISPER_MODEL', 'tiny').strip() or 'tiny'
    script = r"""
import json, sys
try:
    from faster_whisper import WhisperModel
except Exception as e:
    print(json.dumps({'ok': False, 'error': f'import_failed: {e}'}))
    raise SystemExit(0)
clips = sys.argv[1:]
try:
    model = WhisperModel(sys.argv[0] if False else '""" + model_name + r"""', device='cpu', compute_type='int8')
    rows = []
    total_chars = 0
    total_segments = 0
    previews = []
    for clip in clips:
        segments, info = model.transcribe(clip, vad_filter=True)
        texts = []
        seg_count = 0
        for seg in segments:
            text = (seg.text or '').strip()
            if text:
                texts.append(text)
                seg_count += 1
        joined = ' '.join(texts).strip()
        char_count = len(joined)
        total_chars += char_count
        total_segments += seg_count
        previews.append({'clip': clip, 'text_preview': joined[:120], 'char_count': char_count, 'segment_count': seg_count, 'language': getattr(info, 'language', None)})
    print(json.dumps({'ok': True, 'available': True, 'total_chars': total_chars, 'total_segments': total_segments, 'clips': previews}, ensure_ascii=False))
except Exception as e:
    print(json.dumps({'ok': False, 'available': True, 'error': str(e)}, ensure_ascii=False))
"""
    out, err, code = run([py, '-c', script, *clip_paths], check=False)
    raw = (out or '').strip().splitlines()
    if not raw:
        return {'available': False, 'reason': 'no_transcription_output', 'stderr': err.strip()[:400], 'clips': []}
    try:
        data = json.loads(raw[-1])
    except Exception:
        return {'available': False, 'reason': 'bad_transcription_output', 'raw': raw[-1][:400], 'clips': []}
    data['available'] = bool(data.get('available', True))
    return data


def fast_audio_scan(video, media_info):
    if not media_info.get('has_audio'):
        return {
            'has_audio': False,
            'classification': 'no_audio',
            'reason': '文件没有音频流',
            'silence_analysis': {},
            'speech_detection': {'reason': 'no_audio', 'segments': [], 'segments_preview': [], 'tail_segments_preview': []},
        }
    duration = float(media_info.get('duration_seconds') or 0)
    windows = build_fast_audio_windows(duration, clip_seconds=float(os.getenv('REPLICA_FAST_AUDIO_CLIP_SECONDS', '8')), window_count=int(os.getenv('REPLICA_FAST_AUDIO_WINDOWS', '3')))
    with tempfile.TemporaryDirectory(prefix='replica-fast-audio-') as temp_dir:
        clip_paths = []
        clips = []
        for index, window in enumerate(windows, 1):
            clip_path = str(Path(temp_dir) / f'audio_sample_{index:02d}.wav')
            dur = max(1.0, float(window['end']) - float(window['start']))
            run([
                tool_cmd('ffmpeg'), '-y', '-ss', str(window['start']), '-i', video,
                '-t', str(dur), '-vn', '-ac', '1', '-ar', '16000', clip_path
            ], check=False)
            volume = analyze_clip_volume(clip_path) if Path(clip_path).exists() else {'mean_volume_db': None, 'max_volume_db': None}
            clips.append({
                'index': index,
                'start': window['start'],
                'end': window['end'],
                'start_human': format_seconds(window['start']),
                'end_human': format_seconds(window['end']),
                'path': clip_path,
                'volume': volume,
            })
            if Path(clip_path).exists() and Path(clip_path).stat().st_size > 0:
                clip_paths.append(clip_path)
        transcript = transcribe_sample_clips(clip_paths) if clip_paths else {'available': False, 'reason': 'no_audio_clips', 'clips': []}
        total_chars = int(transcript.get('total_chars') or 0)
        total_segments = int(transcript.get('total_segments') or 0)
        active_clips = sum(1 for clip in clips if (clip.get('volume', {}).get('mean_volume_db') or -99) > -40)
        if total_chars >= 24 or total_segments >= 2:
            classification = 'sampled_speech_or_mixed'
            reason = '快速音频扫描检测到可转写语音'
        elif active_clips >= max(1, len(clips) // 2):
            classification = 'sampled_music_or_effects'
            reason = '快速音频扫描显示持续有声，但未识别到明显语音'
        else:
            classification = 'sampled_sparse_or_silent'
            reason = '快速音频扫描显示有效声音较少'
        previews = transcript.get('clips', []) if isinstance(transcript.get('clips'), list) else []
        return {
            'has_audio': True,
            'classification': classification,
            'reason': reason,
            'silence_analysis': {
                'sampled_window_count': len(windows),
                'active_clip_count': active_clips,
                'sampled_windows': windows,
            },
            'speech_detection': {
                'transcriber_available': transcript.get('available', False),
                'transcriber_ok': transcript.get('ok', False),
                'segment_count': total_segments,
                'char_count': total_chars,
                'language': next((row.get('language') for row in previews if row.get('language')), None),
                'text': ' '.join([str(row.get('text_preview', '')).strip() for row in previews if row.get('text_preview')]).strip(),
                'text_preview': ' '.join([str(row.get('text_preview', '')).strip() for row in previews if row.get('text_preview')]).strip()[:600],
                'segments_preview': previews[:6],
                'tail_segments_preview': previews[-6:],
                'segments': previews,
                'reason': transcript.get('reason') or transcript.get('error') or 'fast_audio_scan',
            }
        }


def transcribe_if_possible(video):
    if os.getenv('REPLICA_SKIP_WHISPER', '').strip().lower() in ('1', 'true', 'yes'):
        return {'available': False, 'reason': 'skipped_by_REPLICA_SKIP_WHISPER'}
    py = resolve_whisper_python()
    script = """
import json, sys
try:
    from faster_whisper import WhisperModel
except Exception as e:
    print(json.dumps({'ok': False, 'error': f'import_failed: {e}'}))
    raise SystemExit(0)
video = sys.argv[1]
try:
    model = WhisperModel('small', device='cpu', compute_type='int8')
    segments, info = model.transcribe(video, vad_filter=True)
    rows = []
    for seg in segments:
        text = (seg.text or '').strip()
        if text:
            rows.append({'start': round(seg.start, 2), 'end': round(seg.end, 2), 'text': text})
    full_text = ' '.join([r['text'] for r in rows]).strip()
    payload = {
        'ok': True,
        'language': getattr(info, 'language', None),
        'duration': getattr(info, 'duration', None),
        'segment_count': len(rows),
        'text': full_text[:20000],
        'text_preview': full_text[:600],
        'segments_preview': rows[:12],
        'tail_segments_preview': rows[-12:],
        'segments': rows,
        'char_count': sum(len(r['text']) for r in rows),
    }
    print(json.dumps(payload, ensure_ascii=False))
except Exception as e:
    print(json.dumps({'ok': False, 'error': str(e)}, ensure_ascii=False))
"""
    if not py or not os.path.exists(py):
        return {'available': False, 'reason': 'whisper_python_not_found'}
    out, err, code = run([py, '-c', script, video], check=False)
    raw = (out or '').strip().splitlines()
    if not raw:
        return {'available': False, 'reason': 'no_transcription_output', 'stderr': err.strip()[:400]}
    try:
        data = json.loads(raw[-1])
    except Exception:
        return {'available': False, 'reason': 'bad_transcription_output', 'raw': raw[-1][:400]}
    data['available'] = True
    return data


def analyze_audio(video, media_info):
    if os.getenv('REPLICA_FAST_ANALYSIS', '').strip().lower() in ('1', 'true', 'yes'):
        return fast_audio_scan(video, media_info)
    if not media_info.get('has_audio'):
        return {
            'has_audio': False,
            'classification': 'no_audio',
            'reason': '文件没有音频流'
        }

    duration = media_info.get('duration_seconds', 0)
    _, silence_err, _ = run([
        tool_cmd('ffmpeg'), '-hide_banner', '-i', video,
        '-af', 'silencedetect=noise=-35dB:d=0.5',
        '-f', 'null', '-'
    ], check=False)
    silence = parse_silence(silence_err, duration)

    transcript = transcribe_if_possible(video)
    speech_chars = 0
    speech_segments = 0
    text_preview = ''
    if transcript.get('available') and transcript.get('ok'):
        speech_chars = int(transcript.get('char_count') or 0)
        speech_segments = int(transcript.get('segment_count') or 0)
        text_preview = transcript.get('text_preview') or ''

    if speech_chars >= 40 or speech_segments >= 3:
        if silence.get('non_silence_ratio', 0) >= 0.6:
            classification = 'speech_or_mixed'
            reason = '检测到较明显可转写语音，且非静音比例较高'
        else:
            classification = 'some_speech'
            reason = '检测到部分可转写语音，但整体非静音占比一般'
    else:
        if silence.get('non_silence_ratio', 0) >= 0.7:
            classification = 'music_or_effects'
            reason = '基本无可转写语音，但持续有声，倾向背景音乐/音效/环境音'
        elif silence.get('non_silence_ratio', 0) >= 0.2:
            classification = 'sparse_audio'
            reason = '有部分声音，但语音特征不明显，可能是零散音效或弱背景音乐'
        else:
            classification = 'mostly_silent'
            reason = '大部分时段接近静音'

    return {
        'has_audio': True,
        'classification': classification,
        'reason': reason,
        'silence_analysis': silence,
        'speech_detection': {
            'transcriber_available': transcript.get('available', False),
            'transcriber_ok': transcript.get('ok', False),
            'segment_count': speech_segments,
            'char_count': speech_chars,
            'language': transcript.get('language'),
            'text': transcript.get('text', ''),
            'text_preview': text_preview,
            'segments_preview': transcript.get('segments_preview', []),
            'tail_segments_preview': transcript.get('tail_segments_preview', []),
            'segments': transcript.get('segments', []),
            'error': transcript.get('error'),
            'reason': transcript.get('reason'),
        }
    }


def count_keyword_hits(text, keywords):
    lowered = (text or '').lower()
    total = 0
    for keyword in keywords:
        total += lowered.count(keyword.lower())
    return total


def build_timeline_samples(speech_detection, duration_seconds, bucket_count=6):
    rows = speech_detection.get('segments') or []
    if not rows:
        return []
    duration = max(float(duration_seconds or 0), max(float(row.get('end') or 0) for row in rows))
    if duration <= 0:
        duration = float(rows[-1].get('end') or 0)
    bucket_count = max(1, min(int(bucket_count), len(rows)))
    step = duration / bucket_count if bucket_count else duration
    samples = []
    for index in range(bucket_count):
        start = index * step
        end = duration if index == bucket_count - 1 else (index + 1) * step
        texts = []
        for row in rows:
            row_start = float(row.get('start') or 0)
            row_end = float(row.get('end') or row_start)
            if row_start < end and row_end > start:
                text = (row.get('text') or '').strip()
                if text:
                    texts.append(text)
        joined = ' '.join(texts).strip()
        if not joined:
            continue
        samples.append({
            'index': len(samples) + 1,
            'start': round(start, 2),
            'end': round(end, 2),
            'start_human': format_seconds(start),
            'end_human': format_seconds(end),
            'text_preview': joined[:240],
        })
    return samples


def evaluate_structure_meta(category, media_info, audio):
    speech = audio.get('speech_detection', {})
    transcript_text = (speech.get('text') or speech.get('text_preview') or '').lower()
    filename_text = f"{media_info.get('filename', '')} {media_info.get('path', '')}".lower()
    timeline_samples = build_timeline_samples(speech, media_info.get('duration_seconds', 0))
    warnings = []
    confidence = 'medium'
    challenge_keywords = [
        'bridge', 'narrow', 'cross', 'level', 'lv', 'wheel', 'tire', 'tyre',
        'car', 'track', 'pass', 'stuck', 'fall', 'fell', 'upgrade', 'replace'
    ]
    off_topic_keywords = [
        'bumblebee', 'transform', 'transformer', 'avenge', 'battle', 'robot',
        'weapon', 'enemy', 'city', 'house', 'rescue', 'eyes'
    ]
    challenge_hits = count_keyword_hits(transcript_text, challenge_keywords) + count_keyword_hits(filename_text, challenge_keywords)
    off_topic_hits = count_keyword_hits(transcript_text, off_topic_keywords)

    if category == 'lego_mechanical_challenge':
        confidence = 'high'
        if not speech.get('transcriber_ok'):
            confidence = 'medium'
            warnings.append('当前结构判断主要依赖文件名和时长模板，语音转写不可用。')
        elif int(speech.get('segment_count') or 0) < 3:
            confidence = 'low'
            warnings.append('可用转写片段太少，自动结构判断不可靠。')
        else:
            if challenge_hits <= 4:
                confidence = 'low'
                warnings.append('转写里缺少足够多的桥面/通关/轮胎等关键词，不能把整条视频直接当成单一闯关主线。')
            if off_topic_hits >= 3:
                confidence = 'low'
                warnings.append('转写里出现较多与主挑战无关的角色/变形/复仇类词汇，怀疑视频中混入别的副线或换题材片段。')
            if off_topic_hits and challenge_hits and off_topic_hits >= challenge_hits:
                confidence = 'low'
                warnings.append('文件名像窄桥挑战，但语音内容与文件名不完全一致，后续匹配和出片必须先做人审或二次校验。')
    else:
        if not speech.get('transcriber_ok'):
            confidence = 'low'
            warnings.append('当前视频类型不是强规则命中，且语音转写不可用，自动结构判断可靠性较低。')

    return {
        'confidence': confidence,
        'warnings': warnings,
        'challenge_keyword_hits': challenge_hits,
        'off_topic_keyword_hits': off_topic_hits,
        'timeline_samples': timeline_samples,
    }


def build_report(video, title=None):
    probe = ffprobe_json(video)
    media_info = extract_media_info(probe, video)
    inferred = infer_category(video, media_info['filename'], media_info)
    category = inferred['predicted_category']
    audio = analyze_audio(video, media_info)
    structure_meta = evaluate_structure_meta(category, media_info, audio)
    segments = split_segments(
        media_info['duration_seconds'],
        use_story_labels=(category == 'lego_mechanical_challenge' and structure_meta.get('confidence') != 'low')
    )
    report = {
        'title': title or Path(video).stem,
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'media_info': media_info,
        'classification': inferred,
        'structure_confidence': structure_meta.get('confidence'),
        'content_warnings': structure_meta.get('warnings', []),
        'audio_analysis': audio,
        'transcript': {
            'language': audio.get('speech_detection', {}).get('language'),
            'char_count': audio.get('speech_detection', {}).get('char_count'),
            'segment_count': audio.get('speech_detection', {}).get('segment_count'),
            'text_preview': audio.get('speech_detection', {}).get('text_preview', ''),
            'timeline_samples': structure_meta.get('timeline_samples', []),
        },
        'content_summary': summarize_content(category, media_info, structure_meta),
        'segments': segments,
        'hook_analysis': hook_points(category, media_info),
        'replica_plan': replica_plan(category, media_info),
        'next_upgrade_points': [
            '后续可接入抽帧视觉识别，替代纯规则推断。',
            '后续可接入更强的语音转写与说话人分离。',
            '后续可接入多模态大模型，提升“如何复刻”的针对性。',
        ]
    }
    return report


def markdown_report(report):
    mi = report['media_info']
    aa = report['audio_analysis']
    lines = []
    lines.append(f"# {report['title']}")
    lines.append('')
    lines.append(f"生成时间：{report['generated_at']}")
    lines.append('')
    lines.append('## 一、视频基础信息')
    lines.append(f"- 文件：`{mi['filename']}`")
    lines.append(f"- 时长：{mi['duration_human']} ({mi['duration_seconds']} 秒)")
    lines.append(f"- 分辨率：{mi['width']}x{mi['height']}")
    lines.append(f"- 方向：{mi['orientation']}")
    lines.append(f"- 大小：{mi['size_mb']} MB")
    lines.append(f"- 编码：video={mi['video_codec']} / audio={mi['audio_codec']}")
    lines.append('')
    lines.append('## 二、音频分析')
    lines.append(f"- 是否有音频：{aa.get('has_audio')}")
    lines.append(f"- 判定：`{aa.get('classification')}`")
    lines.append(f"- 原因：{aa.get('reason')}")
    if aa.get('has_audio'):
        sa = aa.get('silence_analysis', {})
        sd = aa.get('speech_detection', {})
        lines.append(f"- 非静音占比：{sa.get('non_silence_ratio')}")
        lines.append(f"- 语音片段数：{sd.get('segment_count')}")
        lines.append(f"- 转写字符数：{sd.get('char_count')}")
        if sd.get('language'):
            lines.append(f"- 识别语言：{sd.get('language')}")
        if sd.get('text_preview'):
            lines.append(f"- 转写预览：{sd.get('text_preview')}")
    lines.append('')
    lines.append('## 三、内容分类')
    lines.append(f"- 预测类型：`{report['classification']['predicted_category']}`")
    lines.append(f"- 规则得分：`{json.dumps(report['classification']['rule_scores'], ensure_ascii=False)}`")
    lines.append(f"- 结构置信度：`{report.get('structure_confidence', 'unknown')}`")
    for warning in report.get('content_warnings', []):
        lines.append(f"- 警告：{warning}")
    lines.append('')
    lines.append('## 四、内容摘要')
    lines.append(report['content_summary'])
    lines.append('')
    transcript = report.get('transcript', {})
    if transcript.get('timeline_samples'):
        lines.append('## 五、转写时间线抽样')
        for item in transcript.get('timeline_samples', []):
            lines.append(
                f"- {item['index']}. {item['start_human']} - {item['end_human']}：{item['text_preview']}"
            )
        lines.append('')
    lines.append('## 六、段落拆解')
    for seg in report['segments']:
        lines.append(f"- {seg['index']}. {seg['label']}（{seg['start_human']} - {seg['end_human']}）：{seg['summary_hint']}")
    lines.append('')
    lines.append('## 七、看点/爆点分析')
    for item in report['hook_analysis']:
        lines.append(f"- {item}")
    lines.append('')
    lines.append('## 八、复刻建议')
    for section, items in report['replica_plan'].items():
        lines.append(f"### {section}")
        for item in items:
            lines.append(f"- {item}")
        lines.append('')
    lines.append('## 九、后续升级方向')
    for item in report['next_upgrade_points']:
        lines.append(f"- {item}")
    lines.append('')
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description='Universal Replica Analyzer MVP')
    ap.add_argument('video', help='本地视频文件路径')
    ap.add_argument('--outdir', default='')
    ap.add_argument('--title', default='')
    args = ap.parse_args()

    video = os.path.abspath(args.video)
    if not os.path.exists(video):
        raise SystemExit(f'视频不存在: {video}')

    report = build_report(video, title=args.title or None)
    root = Path(args.outdir) if args.outdir else DEFAULT_RUNS_DIR / (safe_slug(Path(video).stem) + '-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
    root.mkdir(parents=True, exist_ok=True)

    json_path = root / 'report.json'
    md_path = root / 'report.md'
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    md_path.write_text(markdown_report(report), encoding='utf-8')

    print(f'OK: {json_path}')
    print(f'OK: {md_path}')


if __name__ == '__main__':
    main()
