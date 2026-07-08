# 新闻自动剪辑

这是从 VPS 迁移下来的“新闻自动剪辑主线”本机版，代码已落到：

`.\新闻自动剪辑`

这次只迁移了脚本和运行结构，没有迁移视频、缓存、报告、`.env`、密钥。

## 现在包含什么

- `news_highlight_maker_v1.py` 主脚本
- `run_news_highlight.ps1` 本机单视频启动入口
- `run_news_highlight_batch.ps1` 本机批量入口
- `run_news_highlight.sh` / `run_news_highlight_batch.sh` VPS 原始入口保留
- `requirements.txt` 依赖清单

## 默认目录

- 单条输出：`.\runs\single`
- 批量输出：`.\runs\batch`
- 缓存目录：`.\cache\v1`

## ffmpeg

脚本会优先尝试这里：

`.\ffmpeg\bin`

也可以自己设置环境变量：

- `NEWS_HIGHLIGHT_FFMPEG_DIR`
- `NEWS_HIGHLIGHT_FFMPEG_BIN`
- `NEWS_HIGHLIGHT_FFPROBE_BIN`

## Python 依赖

先装依赖：

```powershell
python -m pip install -r ".\requirements.txt"
```

## API key

如果你要跑完整 AI 主线，可以在同目录放一个 `.env`，例如：

```env
YOUTUBE_SHORTS_OPENAI_API_KEY=你的key
YOUTUBE_SHORTS_OPENAI_BASE_URL=https://gpt-agent.cc/v1
YOUTUBE_SHORTS_MODEL_NAME=kimi-k2.5
```

如果没有 API key，这套脚本现在也能继续跑，但会自动切到本地降级模式：

- 不走 AI story plan
- 不走 AI 画面扫描
- 不走 AI 精排打分
- 改用本地启发式排序先出一版

## 单条运行

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_news_highlight.ps1" "D:\你的视频.mp4" --no-burn-subtitles
```

## 批量运行

默认会扫这里的 mp4：

`.\downloads`

直接运行：

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_news_highlight_batch.ps1"
```

也可以手动指定输入和输出目录：

```powershell
powershell -ExecutionPolicy Bypass -File ".\run_news_highlight_batch.ps1" "D:\输入目录" "D:\输出目录"
```

## 说明

- 默认 Whisper 模型是 `tiny`
- 脚本依然保留了 VPS 主线的报告输出
- `report.json`、`candidate_frames`、`scan_frames`、`clips` 都会在每次运行输出目录里生成
