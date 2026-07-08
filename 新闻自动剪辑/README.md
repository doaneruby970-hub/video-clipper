# Auto News Clipping

Local Windows port of the news highlight auto-clipping pipeline migrated from VPS.

Only scripts and run structures were migrated. No videos, caches, reports, `.env`, or keys were included.

## What's Included

- `news_highlight_maker_v1.py` — main script
- `run_news_highlight.ps1` — single-video launcher
- `run_news_highlight_batch.ps1` — batch launcher
- `run_news_highlight.sh` / `run_news_highlight_batch.sh` — original VPS launchers (kept for reference)
- `requirements.txt` — dependencies

## Default Directories

- Single output: `.\runs\single`
- Batch output: `.\runs\batch`
- Cache directory: `.\cache\v1`

## ffmpeg

The script tries `.\ffmpeg\bin` first. You can also set these environment variables:

- `NEWS_HIGHLIGHT_FFMPEG_DIR`
- `NEWS_HIGHLIGHT_FFMPEG_BIN`
- `NEWS_HIGHLIGHT_FFPROBE_BIN`

## Python Dependencies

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
- No AI story plan
- No AI visual frame scanning
- No AI fine-grained scoring
- Falls back to local heuristic ranking

## Single Run

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_news_highlight.ps1" "D:\your_video.mp4" --no-burn-subtitles
```

## Batch Run

Default scans MP4 files in `.\downloads`:

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_news_highlight_batch.ps1"
```

Or specify custom input and output directories:

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_news_highlight_batch.ps1" "D:\input_dir" "D:\output_dir"
```

## Notes

- Default Whisper model is `tiny`
- The script still produces VPS-style reports
- `report.json`, `candidate_frames`, `scan_frames`, and `clips` are generated in each run's output directory
