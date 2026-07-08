#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 /path/to/video.mp4 [extra args...]" >&2
  exit 1
fi

export NEWS_HIGHLIGHT_WHISPER_MODEL="${NEWS_HIGHLIGHT_WHISPER_MODEL:-tiny}"

exec /root/news-highlights-venv/bin/python /root/news_highlight_maker_v1.py "$@"
