# 足球比赛集锦自动剪辑

这是从 VPS 迁移下来的“足球/比赛集锦自动剪辑主线”本机版，代码位置：

`.\足球比赛集锦自动剪辑`

这次只迁移脚本和运行结构，没有迁移视频、缓存、报告、`.env`、密钥。

## 包含内容

- `football_highlight_maker_v2_1.py` 主脚本
- `run_football_highlight.ps1` 单视频入口
- `run_football_highlight_batch.ps1` 批量入口
- `requirements.txt` 依赖清单

## 默认目录

- 单条输出：`.\runs\single`
- 批量输出：`.\runs\batch`
- 缓存目录：`.\cache\v2_1`

## ffmpeg

脚本会优先尝试：

`.\ffmpeg\bin`

也可以手动设置：

- `FOOTBALL_HIGHLIGHT_FFMPEG_DIR`
- `FOOTBALL_HIGHLIGHT_FFMPEG_BIN`
- `FOOTBALL_HIGHLIGHT_FFPROBE_BIN`

## 依赖安装

```powershell
python -m pip install -r ".\requirements.txt"
```

## API key

如果你要跑完整 AI 主线，可在同目录放 `.env`：

```env
YOUTUBE_SHORTS_OPENAI_API_KEY=你的key
YOUTUBE_SHORTS_OPENAI_BASE_URL=https://gpt-agent.cc/v1
YOUTUBE_SHORTS_MODEL_NAME=kimi-k2.5
```

如果没有 API key，这套脚本现在也能跑，会切到本地降级模式：

- 不走 AI 画面扫描
- 不走 AI 精排打分
- 改用本地音量/转场启发式先出集锦

## 单条运行

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_football_highlight.ps1" "D:\你的视频.mp4"
```

## 批量运行

默认扫描：

`.\downloads`

直接运行：

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_football_highlight_batch.ps1"
```

也可以手动指定输入和输出目录：

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_football_highlight_batch.ps1" "D:\输入目录" "D:\输出目录"
```
