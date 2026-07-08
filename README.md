# Video Clipper

Automated video clipping and analysis toolkit, consisting of three major subsystems: news highlight clipping, football match highlight clipping, and viral video replication analysis.

## Features

### Subsystem 1: Auto News Clipping (`新闻自动剪辑/`)
- Multi-dimensional highlight candidate search based on audio loudness curves, scene change detection, and Whisper speech transcription
- Invokes LLM for visual scanning and scoring of keyframes, automatically identifying anchor shots, lower-thirds, press conferences, and breaking news footage
- Optional LLM-driven story plan generation (opening / background / evidence / impact / closing), assigning clips by role
- Outputs a 45-90 second news summary video with ASS subtitles and a full analysis report

### Subsystem 2: Auto Football Highlight Clipping (`足球比赛集锦自动剪辑/`)
- Specialized football scene LLM visual scoring (goals, saves, celebrations, box attacks, slow-motion replays, etc.)
- Combines audio peaks and scene change points to extract highlight candidate clips
- No dependency on speech transcription; purely video + audio driven, suitable for multilingual match recordings
- Outputs ~60-second match highlight reel

### Subsystem 3: Viral Video Replication Analysis & Auto Production (`旁路线：复刻分析自动出片工具/`)
- **Basic Video Analysis**: Auto-detect resolution, duration, audio/video codec, orientation; classify video type (8 routes: LEGO mechanical challenges, news, tutorials, product showcases, game highlights, plot twists, sports highlights, general mashups)
- **Audio Analysis**: Silence detection + faster-whisper speech transcription + keyword hit statistics + structure confidence assessment + off-topic/subplot intrusion warnings
- **LLM-Enhanced Report**: Feed analysis results to LLM to generate content summary, viral-point analysis, audio strategy, commentary style, title suggestions, and multi-dimension replication plan
- **Auto Replication Plan Generation**: One-click generation of replicability score, shot checklist, level script template, commentary template, storyboard list, short-video segmentation plan
- **Dual-Video Matching Replication**: Given a viral example video + your raw footage video, LLM performs structural alignment and outputs match score, reusable clips, missing shots, reshoot plan, Chinese commentary script, TTS dubbing plan, and editing timeline
- **Per-Second Grouped Visual Analysis**: Extract frames at 1fps, group by 30 frames (30 seconds), send each group to visual LLM for per-frame fine-grained analysis, tracking level tags, pass/fail states, modification steps, and other details
- **All-in-One Viral Candidate Production Engine**: Auto-identify content route → LLM director planning → multi-variant generation (30s/45s/60s) → viral scorecard evaluation → local rework/fix → optional actual rendering and export
- **Video Rendering Pipeline**: ffmpeg clip concatenation + CosyVoice / eSpeak / Windows SAPI TTS Chinese dubbing + SRT subtitle burn-in + source audio bed mixing
- **Post-Render Auto Review**: After export, automatically detect black frames, frozen frames, size errors, audio missing/low volume issues and score them
- **Batch Processing**: Run the all-in-one viral candidate engine in batch across an entire directory, outputting summary reports

## Environment Requirements

- Python 3.10+
- ffmpeg / ffprobe (required, available in `PATH` or point to `C:\ffmpeg\bin`)
- faster-whisper (speech transcription, optional but recommended; some features degrade without it)
- LLM API key (optional but recommended; falls back to local rules otherwise)
- CosyVoice local service (TTS dubbing, optional; auto-degrades to eSpeak / Windows SAPI when unavailable)
- Windows 10/11 (some hardcoded paths are Windows-specific; Linux requires config adjustments)

### Python Dependencies

**News Auto Clipping & Football Highlight Clipping:**
```
faster-whisper==1.2.1
ctranslate2==4.7.1
onnxruntime==1.25.1
av==17.0.1
numpy==2.4.4
huggingface-hub>=0.34.0
tokenizers>=0.22.0
tqdm>=4.67.0
```

**Side Route: Replication Analysis & Auto Production Tool (includes all above, plus):**
```
requests>=2.31.0
```

## Installation

```bash
git clone https://github.com/doaneruby970-hub/video-clipper.git video-clipper
cd video-clipper
pip install -r 新闻自动剪辑/requirements.txt
```

## Configuration

Create a `.env` file in the subsystem directory you intend to use (refer to `.env.example` in the project root):

```bash
# General LLM config (used by news clipping, football highlights)
YOUTUBE_SHORTS_OPENAI_API_KEY=your_api_key_here
YOUTUBE_SHORTS_OPENAI_BASE_URL=https://api.deepseek.com
YOUTUBE_SHORTS_MODEL_NAME=deepseek-chat

# LLM config for replication analysis tool
REPLICA_LLM_API_KEY=your_api_key_here
REPLICA_LLM_BASE_URL=https://api.deepseek.com
REPLICA_LLM_MODEL=deepseek-chat
```

Key environment variables:
| Variable | Purpose | Default |
|---|---|---|
| `YOUTUBE_SHORTS_OPENAI_API_KEY` | News/football subsystem API key | None |
| `YOUTUBE_SHORTS_OPENAI_BASE_URL` | API endpoint | `https://gpt-agent.cc/v1` |
| `YOUTUBE_SHORTS_MODEL_NAME` | Model name | `kimi-k2.5` |
| `REPLICA_LLM_API_KEY` | Replication analysis subsystem API key | None |
| `REPLICA_LLM_BASE_URL` | API endpoint | None |
| `REPLICA_LLM_MODEL` | Model name | None |
| `NEWS_HIGHLIGHT_FFMPEG_DIR` | News subsystem ffmpeg directory | `C:\ffmpeg\bin` |
| `FOOTBALL_HIGHLIGHT_FFMPEG_DIR` | Football subsystem ffmpeg directory | `C:\ffmpeg\bin` |
| `REPLICA_FFMPEG_DIR` | Replication analysis subsystem ffmpeg directory | `C:\ffmpeg\bin` |
| `REPLICA_WHISPER_PYTHON` | Python interpreter path for Whisper | Current Python |
| `REPLICA_SKIP_WHISPER` | Set to `1` to skip speech transcription | None |
| `REPLICA_FAST_ANALYSIS` | Set to `1` to use fast audio scan mode | None |
| `COSYVOICE_SERVICE_URL` | CosyVoice TTS service address | `http://127.0.0.1:50000` |
| `COSYVOICE_DISABLE` | Set to `1` to disable CosyVoice TTS | None |

## Usage

### Auto News Clipping

```bash
cd 新闻自动剪辑
python news_highlight_maker_v1.py <video_file_path> \
  --duration 65 \
  --clip-length 13 \
  --scan-interval 5 \
  --output-name final_news_highlight_v1.mp4
```

Key parameters:
- `--duration`: Target output duration (seconds), default 65
- `--min-source-duration`: Minimum source video duration, default 120 seconds
- `--clip-length`: Length of each candidate clip, default 13 seconds
- `--no-cache`: Disable computation cache (force re-analysis)
- `--no-burn-subtitles`: Do not burn in subtitles
- `--no-story-plan`: Do not use LLM for story plan generation

### Auto Football Highlight Clipping

```bash
cd 足球比赛集锦自动剪辑
python football_highlight_maker_v2_1.py <video_file_path> \
  --duration 60 \
  --clip-length 10 \
  --output-name final_highlight_v2_1.mp4
```

### Viral Video Replication Analysis (Single Video)

```bash
cd 旁路线：复刻分析自动出片工具

# Basic analysis
python analyzer.py <video_file_path> --title "My Video"

# LLM-enhanced analysis (requires analyzer to generate report.json first)
python llm_enhance.py <report.json path>

# One-click auto replication (analysis + LLM enhancement + replication plan generation)
python auto_replicate.py <video_file_path> --title "My Video"
```

### Dual-Video Matching Replication

```bash
python dual_replicate.py \
  --example-video <viral_example_video> \
  --material-video <your_raw_footage_video> \
  --outdir <output_directory> \
  --title "Dual Video Replication Plan"
```

### Dual-Video Per-Group Visual Analysis Replication

```bash
python run_group_replica.py \
  --example-video <example_video> \
  --material-video <raw_footage_video> \
  --outdir <output_directory> \
  --group-size 30
```

### All-in-One Viral Candidate Production Engine (auto-detects content route)

```bash
# Generate plan only, no rendering
python viral_factory.py --material-video <raw_footage_video>

# Generate plan and render output
python viral_factory.py --material-video <raw_footage_video> --render

# Specify a viral example video for matching replication
python viral_factory.py \
  --material-video <raw_footage_video> \
  --example-video <example_video> \
  --render

# Fast screening mode (skip slow transcription, shorten visual scan)
python viral_factory.py --material-video <raw_footage_video> --fast

# Pure local rules mode (no LLM calls)
python viral_factory.py --material-video <raw_footage_video> --no-llm

# Enable per-second grouped visual analysis
python viral_factory.py \
  --material-video <raw_footage_video> \
  --example-video <example_video> \
  --group-vision \
  --group-size 10
```

### Batch Processing

```bash
python viral_batch.py --input-dir <video_folder> --render
```

### Post-Render Auto Review

```bash
python post_review.py <rendered_video_file>
```

### Standalone Visual Scan

```bash
python visual_scan.py <video_file> --max-scan-seconds 240
```

## Notes

1. **ffmpeg is required**: All subsystems depend on ffmpeg/ffprobe for video analysis, frame extraction, and rendering. Ensure ffmpeg is in PATH, or point to the installation directory via the corresponding environment variable.
2. **LLM is optional**: Without API key configured, the system degrades to pure local rules (audio peaks, scene changes, keyword matching) but can still output basic results.
3. **Whisper is optional**: Without faster-whisper installed, speech transcription is automatically skipped, and the news clipping storyline and subtitle quality will degrade.
4. **Caching mechanism**: The news and football subsystems use JSON caching based on video fingerprints. Re-analyzing the same video will hit the cache directly, avoiding repeated API calls.
5. **LLM single-task lock**: In the replication analysis subsystem, multiple modules (group_vision_llm, group_align_llm, viral_factory) share a file lock to ensure only one LLM request is sent at a time, preventing API concurrency limits from being exceeded.
6. **Hardcoded paths**: Some modules default ffmpeg path to `C:\ffmpeg\bin`. CosyVoice Python path, prompt_wav path, etc., have Windows defaults. Deploying to Linux requires overriding via environment variables.
7. **TTS degradation chain**: Dubbing priority: CosyVoice Zero-Shot > eSpeak > Windows SAPI > silent placeholder. When no TTS is available, rendering will not be blocked, but the output video will have no voice.
8. **Material quality gating**: The all-in-one viral candidate engine evaluates whether the material is suitable for production at multiple stages (visual scan, LLM judgment, scorecard). When quality is insufficient, it outputs a `reject` status and refuses to render.
9. **Output directory**: All subsystems default to outputting into their respective `runs/` subdirectory, configurable via `--outdir`.
