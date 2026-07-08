# Auto Football Highlight Clipping

Local Windows port of the football/sports highlight auto-clipping pipeline migrated from VPS.

Only scripts and run structures were migrated. No videos, caches, reports, `.env`, or keys were included.

## What's Included

- `football_highlight_maker_v2_1.py` — main script
- `run_football_highlight.ps1` — single-video launcher
- `run_football_highlight_batch.ps1` — batch launcher
- `requirements.txt` — dependencies

## Default Directories

- Single output: `.\runs\single`
- Batch output: `.\runs\batch`
- Cache directory: `.\cache\v2_1`

## ffmpeg

The script tries `.\ffmpeg\bin` first. You can also set these environment variables:

- `FOOTBALL_HIGHLIGHT_FFMPEG_DIR`
- `FOOTBALL_HIGHLIGHT_FFMPEG_BIN`
- `FOOTBALL_HIGHLIGHT_FFPROBE_BIN`

## Dependencies

```powershell
python -m pip install -r ".\requirements.txt"
```

## API Key

For the full AI pipeline, place a `.env` file in the same directory:

```env
YOUTUBE_SHORTS_OPENAI_API_KEY=your_key
YOUTUBE_SHORTS_OPENAI_BASE_URL=https://gpt-agent.cc/v1
YOUTUBE_SHORTS_MODEL_NAME=kimi-k2.5
```

Without an API key, the script degrades gracefully:
- No AI visual frame scanning
- No AI fine-grained scoring
- Falls back to local volume/transition heuristics for highlight extraction

## Single Run

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_football_highlight.ps1" "D:\your_video.mp4"
```

## Batch Run

Default scans MP4 files in `.\downloads`:

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_football_highlight_batch.ps1"
```

Or specify custom input and output directories:

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_football_highlight_batch.ps1" "D:\input_dir" "D:\output_dir"
```
