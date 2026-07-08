#!/usr/bin/env bash
set -euo pipefail

INPUT_DIR="${1:-/opt/yt-dlp/downloads}"
OUTPUT_ROOT="${2:-/root/news_highlights_batch}"
MODEL_NAME="${NEWS_HIGHLIGHT_WHISPER_MODEL:-tiny}"

export NEWS_HIGHLIGHT_WHISPER_MODEL="$MODEL_NAME"
mkdir -p "$OUTPUT_ROOT"
SUMMARY="$OUTPUT_ROOT/batch_summary.jsonl"
touch "$SUMMARY"

slugify() {
  local base="$1"
  base="${base%.*}"
  base="$(printf '%s' "$base" | tr '[:upper:]' '[:lower:]')"
  base="$(printf '%s' "$base" | sed -E 's/[^a-z0-9]+/_/g; s/^_+|_+$//g; s/_+/_/g')"
  printf '%.80s' "${base:-video}"
}

summarize_report() {
  local report="$1"
  python3 - "$report" <<'PY'
import json
import sys

path = sys.argv[1]
with open(path, "r", encoding="utf-8") as handle:
    report = json.load(handle)
print(json.dumps({
    "video": report.get("video"),
    "status": report.get("status"),
    "title": report.get("title"),
    "source_duration": report.get("duration"),
    "selected_duration": report.get("selected_duration"),
    "selected_count": len(report.get("selected", [])),
    "final": report.get("final"),
    "message": report.get("message", ""),
}, ensure_ascii=False))
PY
}

find "$INPUT_DIR" -maxdepth 1 -type f -iname '*.mp4' -print0 | sort -z | while IFS= read -r -d '' video; do
  name="$(basename "$video")"
  hash="$(printf '%s' "$video" | sha1sum | cut -c1-10)"
  outdir="$OUTPUT_ROOT/$(slugify "$name")_$hash"
  report="$outdir/report.json"

  if [[ -s "$report" ]]; then
    status="$(python3 - "$report" <<'PY'
import json
import sys
print(json.load(open(sys.argv[1], encoding="utf-8")).get("status", ""))
PY
)"
    if [[ "$status" == "ok" || "$status" == skipped_* ]]; then
      echo "SKIP existing $status: $name"
      summarize_report "$report" >> "$SUMMARY"
      continue
    fi
  fi

  mkdir -p "$outdir"
  echo "RUN: $name"
  if /root/run_news_highlight.sh "$video" \
      --outdir "$outdir" \
      --duration 65 \
      --min-source-duration 120 \
      --min-output-duration 60 \
      --clip-length 13 \
      --scan-interval 5 \
      --min-score 4 \
      --min-clip-duration 8 \
      --max-clips 6 \
      --no-burn-subtitles 2>&1 | tee "$outdir/run.log"; then
    summarize_report "$report" >> "$SUMMARY"
  else
    printf '{"video":%s,"status":"failed","outdir":%s}\n' \
      "$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1], ensure_ascii=False))' "$video")" \
      "$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1], ensure_ascii=False))' "$outdir")" >> "$SUMMARY"
  fi
done

echo "Summary: $SUMMARY"
