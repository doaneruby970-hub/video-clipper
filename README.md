# Video Clipper

视频自动剪辑与分析工具集，包含新闻高光剪辑、足球比赛集锦剪辑、爆款视频复刻分析三大子系统。

## 功能特性

### 子系统一：新闻自动剪辑 (`新闻自动剪辑/`)
- 基于音频响度曲线、场景变化检测、Whisper 语音转写进行多维度高光候选搜索
- 调用大模型对关键帧做视觉扫描评分，自动识别主播镜头、字幕条、发布会、突发事件画面
- 可选用大模型生成故事线规划（开场 / 背景 / 证据 / 影响 / 收尾），按角色分配片段
- 输出带有 ASS 字幕的 45-90 秒新闻摘要视频和完整分析报告

### 子系统二：足球比赛集锦自动剪辑 (`足球比赛集锦自动剪辑/`)
- 专用足球场景大模型视觉评分（进球、扑救、庆祝、禁区进攻、慢镜回放等）
- 结合音频峰值和画面变化点提取高光候选片段
- 不依赖语音转写，纯画面+音频驱动，适用于多语种比赛录像
- 输出 60 秒级比赛高光集锦

### 子系统三：爆款视频复刻分析自动出片 (`旁路线：复刻分析自动出片工具/`)
- **视频基础分析**：自动探测分辨率、时长、音视频编码、画面方向，分类视频类型（乐高机械挑战、新闻、教程、产品展示、游戏高光、剧情反转、体育集锦、通用混剪等 8 种路线）
- **音频分析**：静音检测 + faster-whisper 语音转写 + 关键词命中统计 + 结构置信度评估 + 偏题/混入副线警告
- **LLM 增强报告**：将分析结果送入大模型，生成内容摘要、爆点分析、音频策略、解说风格、标题建议、分维度复刻方案
- **自动复刻方案生成**：一键生成可复刻性评分、拍摄清单、关卡脚本模板、解说模板、分镜清单、短视频拆条方案
- **双视频匹配复刻**：给定爆款例子视频 + 已拍素材视频，大模型自动做结构对齐，输出匹配度评分、可复用片段、缺失镜头、补拍计划、中文解说稿、TTS 配音方案、剪辑时间线
- **逐秒分组视觉分析**：将视频以 1fps 抽帧并按 30 帧（30 秒）分组，每组送视觉大模型做精细逐帧分析，追踪关卡标签、成败状态、改装步骤等细节
- **全能爆款候选成片机**：自动识别题材路线 -> 大模型总导演规划 -> 多版变体生成（30s/45s/60s）-> 爆款评分卡评估 -> 本地返工修复 -> 可选实际渲染出片
- **视频渲染链路**：ffmpeg 视频片段拼接 + CosyVoice / eSpeak / Windows SAPI TTS 中文配音 + SRT 字幕烧录 + 源音频底床混音
- **成片自动复看**：输出后自动检测黑场、冻结帧、尺寸错误、音频丢失/过低等质量问题并打分
- **批量处理**：支持对整个目录批量跑全能候选成片机，输出汇总报告

## 环境要求

- Python 3.10+
- ffmpeg / ffprobe（必需，`PATH` 中可用或指向 `C:\ffmpeg\bin`）
- faster-whisper（语音转写，可选但建议安装，否则部分功能降级）
- 大模型 API 密钥（可选但建议配置，否则仅使用本地规则）
- CosyVoice 本地服务（TTS 配音，可选；不可用时自动降级到 eSpeak / Windows SAPI）
- Windows 10/11（部分硬编码路径与 Windows 相关，Linux 需调整配置）

### Python 依赖

**新闻自动剪辑 & 足球比赛集锦自动剪辑：**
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

**旁路线：复刻分析自动出片工具（包含以上全部，额外增加）：**
```
requests>=2.31.0
```

## 安装

```bash
git clone https://github.com/doaneruby970-hub/video-clipper.git video-clipper
cd video-clipper
pip install -r 新闻自动剪辑/requirements.txt
```

## 配置

在需要使用的子系统目录下创建 `.env` 文件（参考项目根目录 `.env.example`）：

```bash
# 通用大模型配置（新闻剪辑、足球集锦用）
YOUTUBE_SHORTS_OPENAI_API_KEY=your_api_key_here
YOUTUBE_SHORTS_OPENAI_BASE_URL=https://api.deepseek.com
YOUTUBE_SHORTS_MODEL_NAME=deepseek-chat

# 复刻分析工具用的大模型配置
REPLICA_LLM_API_KEY=your_api_key_here
REPLICA_LLM_BASE_URL=https://api.deepseek.com
REPLICA_LLM_MODEL=deepseek-chat
```

关键环境变量说明：
| 变量 | 用途 | 默认值 |
|---|---|---|
| `YOUTUBE_SHORTS_OPENAI_API_KEY` | 新闻/足球子系统 API 密钥 | 无 |
| `YOUTUBE_SHORTS_OPENAI_BASE_URL` | API 端点 | `https://gpt-agent.cc/v1` |
| `YOUTUBE_SHORTS_MODEL_NAME` | 模型名称 | `kimi-k2.5` |
| `REPLICA_LLM_API_KEY` | 复刻分析子系统 API 密钥 | 无 |
| `REPLICA_LLM_BASE_URL` | API 端点 | 无 |
| `REPLICA_LLM_MODEL` | 模型名称 | 无 |
| `NEWS_HIGHLIGHT_FFMPEG_DIR` | 新闻子系统 ffmpeg 目录 | `C:\ffmpeg\bin` |
| `FOOTBALL_HIGHLIGHT_FFMPEG_DIR` | 足球子系统 ffmpeg 目录 | `C:\ffmpeg\bin` |
| `REPLICA_FFMPEG_DIR` | 复刻分析子系统 ffmpeg 目录 | `C:\ffmpeg\bin` |
| `REPLICA_WHISPER_PYTHON` | Whisper 运行的 Python 解释器路径 | 当前 Python |
| `REPLICA_SKIP_WHISPER` | 设为 `1` 跳过语音转写 | 无 |
| `REPLICA_FAST_ANALYSIS` | 设为 `1` 使用快速音频扫描模式 | 无 |
| `COSYVOICE_SERVICE_URL` | CosyVoice TTS 服务地址 | `http://127.0.0.1:50000` |
| `COSYVOICE_DISABLE` | 设为 `1` 禁用 CosyVoice TTS | 无 |

## 使用方式

### 新闻自动剪辑

```bash
cd 新闻自动剪辑
python news_highlight_maker_v1.py <视频文件路径> \
  --duration 65 \
  --clip-length 13 \
  --scan-interval 5 \
  --output-name final_news_highlight_v1.mp4
```

主要参数：
- `--duration`：目标成片时长（秒），默认 65
- `--min-source-duration`：源视频最短时长要求，默认 120 秒
- `--clip-length`：每个候选片段的长度，默认 13 秒
- `--no-cache`：禁用计算缓存（强制重新分析）
- `--no-burn-subtitles`：不烧录字幕
- `--no-story-plan`：不使用大模型生成故事线

### 足球比赛集锦自动剪辑

```bash
cd 足球比赛集锦自动剪辑
python football_highlight_maker_v2_1.py <视频文件路径> \
  --duration 60 \
  --clip-length 10 \
  --output-name final_highlight_v2_1.mp4
```

### 爆款视频复刻分析 (单视频)

```bash
cd 旁路线：复刻分析自动出片工具

# 基础分析
python analyzer.py <视频文件路径> --title "我的视频"

# LLM 增强分析（需要 analyzer 先跑出 report.json）
python llm_enhance.py <report.json 路径>

# 一键自动复刻（分析 + LLM增强 + 生成复刻方案）
python auto_replicate.py <视频文件路径> --title "我的视频"
```

### 双视频匹配复刻

```bash
python dual_replicate.py \
  --example-video <爆款例子视频> \
  --material-video <你的素材视频> \
  --outdir <输出目录> \
  --title "双视频复刻方案"
```

### 双视频逐组视觉分析复刻

```bash
python run_group_replica.py \
  --example-video <例子视频> \
  --material-video <素材视频> \
  --outdir <输出目录> \
  --group-size 30
```

### 全能爆款候选成片机（会自动识别题材路线）

```bash
# 仅生成方案，不渲染
python viral_factory.py --material-video <素材视频>

# 生成方案并渲染出片
python viral_factory.py --material-video <素材视频> --render

# 指定爆款例子视频，匹配复刻
python viral_factory.py \
  --material-video <素材视频> \
  --example-video <例子视频> \
  --render

# 快速筛选模式（跳过慢速转写，缩短视觉扫描）
python viral_factory.py --material-video <素材视频> --fast

# 纯本地规则模式（不调用大模型）
python viral_factory.py --material-video <素材视频> --no-llm

# 启用逐秒分组视觉分析
python viral_factory.py \
  --material-video <素材视频> \
  --example-video <例子视频> \
  --group-vision \
  --group-size 10
```

### 批量处理

```bash
python viral_batch.py --input-dir <视频文件夹> --render
```

### 成片后自动复看

```bash
python post_review.py <已渲染的视频文件>
```

### 单独运行视觉扫描

```bash
python visual_scan.py <视频文件> --max-scan-seconds 240
```

## 注意事项

1. **ffmpeg 必需**：所有子系统都依赖 ffmpeg/ffprobe 做视频分析、抽帧和渲染。确保 ffmpeg 在 PATH 中，或通过对应的环境变量指向安装目录。
2. **大模型可选**：不配置 API 密钥时，系统会降级为纯本地规则运行（音频峰值、场景变化、关键词匹配），但仍能输出基础结果。
3. **Whisper 可选**：不安装 faster-whisper 时，语音转写功能自动跳过，新闻剪辑的故事线和字幕质量会下降。
4. **缓存机制**：新闻和足球子系统使用基于视频指纹的 JSON 缓存，重复分析同一视频时直接命中缓存，避免重复调用 API。
5. **LLM 单任务锁**：复刻分析子系统中多个模块（group_vision_llm、group_align_llm、viral_factory）共用一把文件锁，确保同时只发一个 LLM 请求，防止 API 并发超限。
6. **硬编码路径**：部分模块默认 ffmpeg 路径为 `C:\ffmpeg\bin`，CosyVoice Python 路径、prompt_wav 路径等有 Windows 默认值，部署到 Linux 需通过环境变量覆盖。
7. **TTS 降级链**：配音优先级为 CosyVoice Zero-Shot > eSpeak > Windows SAPI > 静音占位。无可用 TTS 时不会阻断渲染，但成片将无声。
8. **素材质量门控**：全能爆款候选成片机会在多个阶段判断素材是否适合出片（视觉扫描、大模型判定、评分卡），质量不达标时输出 `reject` 状态并拒绝渲染。
9. **输出目录**：所有子系统默认输出到各自目录下的 `runs/` 子目录，可通过 `--outdir` 参数指定。
