# Universal Replica Analyzer (MVP)

First-generation universal replica analyzer, originally deployed on a VPS. Takes a local video file as input and outputs:

- Basic video information
- Timeline segmentation
- Content summary
- Highlights / viral points analysis
- Replication recommendations
- JSON report
- Markdown report

## Usage

```bash
cd /root/universal-replica-analyzer
python3 analyzer.py /path/to/video.mp4
```

Optional arguments:

```bash
python3 analyzer.py /path/to/video.mp4 --outdir /root/some-report-dir --title "Custom Title"
```

## Output

Default output path:

```
/root/universal-replica-analyzer/runs/<video_name_timestamp>/
```

Generated files:

- `report.json`
- `report.md`

## Current MVP Capabilities

- ffprobe media info extraction
- Automatic timeline segmentation by duration
- Rule-based content classification using filename, duration, aspect ratio, and path
- Structured suggestions on "why it works" and "how to replicate it"
- Architecture ready for future integration: frame extraction, multimodal recognition, LLM analysis

## AI-Powered Auto Replication Entry Point

One-command:

```bash
cd /root/universal-replica-analyzer
python3 auto_replicate.py "/path/to/video.mp4" --outdir /root/universal-replica-analyzer/runs/your-run --title "Your Project Name"
```

In addition to `report.json` / `report_llm.md`, the following artifacts are generated:

- `replica_package.json` — complete replication package
- `replica_package.md` — human-readable replication plan
- `storyboard.json` — shot list
- `shorts_plan.json` — short-video segmentation plan

This entry point is designed for: input a video → auto-produce an executable replication plan.

## Dual-Video Auto Replication Entry Point

```bash
cd /root/universal-replica-analyzer
python3 dual_replicate.py   --example-video "/path/to/example.mp4"   --material-video "/path/to/material.mp4"   --outdir /root/universal-replica-analyzer/runs/dual-run   --title "Dual Video Replication Plan"
```

Purpose:
- `example-video` = reference viral / example video
- `material-video` = your pre-shot raw footage

Artifacts:
- `example_analysis/` — example video analysis
- `material_analysis/` — material video analysis
- `dual_replica_package.json`
- `dual_replica_package.md`

This entry point is designed for the workflow of "raw footage + example video — both are required."

## Auto Render MVP

```bash
cd /root/universal-replica-analyzer
python3 dual_render.py   --dual-package /root/universal-replica-analyzer/runs/dual-bridge-vs-example/dual_replica_package.json   --material-video "/path/to/your/clips/folder/video.mp4"   --outdir /root/universal-replica-analyzer/runs/dual-bridge-render
```

Artifacts:
- `auto_subtitles.srt`
- `tts_espeak.wav`
- `silent_compilation.mp4`
- `*_auto_render.mp4`
- `render_manifest.json`

Notes:
- This is the first MVP of "auto render to final video"
- Automatically pulls `edit_timeline` / `voiceover_script_cn` from the dual replica package
- Automatically extracts material clips, concatenates, dubs, burns subtitles, and exports the final video
