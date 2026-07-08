# 旁路线：复刻分析自动出片工具

这是从 VPS 迁移下来的 `universal-replica-analyzer` 本机版，位置：

`.\AI全自动剪辑\旁路线：复刻分析自动出片工具`

这次只迁移了代码和运行结构，没有迁移：

- 视频
- `.env`
- `runs` 里的历史产物
- 远端密钥

## 已迁移的核心脚本

- `analyzer.py`：单视频基础分析
- `llm_enhance.py`：用 LLM 增强报告
- `auto_replicate.py`：单视频自动生成复刻方案
- `dual_replicate.py`：例子视频 + 素材视频，自动匹配复刻方案
- `dual_render.py`：根据双视频复刻方案自动出片
- `viral_factory.py`：全能爆款候选成片入口，自动识别类型、规划多版、渲染、质检
- `visual_scan.py`：视觉扫描，抽帧证据、场景变化、黑场/静止检测、候选片段
- `viral_batch.py`：批量素材入口，文件夹级别筛选、规划、出片

## 已补的 Windows 启动入口

- `run_analyzer.ps1`
- `run_auto_replicate.ps1`
- `run_dual_replicate.ps1`
- `run_dual_render.ps1`
- `run_viral_factory.ps1`
- `run_viral_batch.ps1`

## 默认目录

- 运行输出：`.\AI全自动剪辑\旁路线：复刻分析自动出片工具\runs`

## ffmpeg

脚本会优先尝试：

`C:\ffmpeg\bin`

也可以手动设置：

- `REPLICA_FFMPEG_DIR`
- `REPLICA_FFMPEG_BIN`
- `REPLICA_FFPROBE_BIN`

## Python 依赖

```powershell
python -m pip install -r ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\requirements.txt"
```

## LLM 配置

如果你要启用 LLM 增强和双视频智能匹配，可在当前目录放 `.env`：

```env
REPLICA_LLM_API_KEY=你的key
REPLICA_LLM_BASE_URL=https://gpt-agent.cc/v1
REPLICA_LLM_MODEL=kimi-k2.5
```

没有 `.env` 也能跑基础分析，只是：

- `llm_enhance.py` 不会真正调用模型
- `dual_replicate.py` 会生成空的匹配结果骨架

## Whisper 说明

`analyzer.py` 会优先用当前 Python 环境里的 `faster-whisper` 做转写。

如果你想指定另一套 Python，可设置：

- `REPLICA_WHISPER_PYTHON`

## 自动出片说明

`dual_render.py` 现在已经适配本机：

- 有 `espeak` 时会生成 TTS 音频
- 没有 `espeak` 时会自动退化成静音 WAV，占位把成片链路打通

## 示例

单视频分析：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_analyzer.ps1" "D:\例子视频.mp4"
```

单视频自动复刻方案：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_auto_replicate.ps1" "D:\例子视频.mp4"
```

双视频复刻方案：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_dual_replicate.ps1" --example-video "D:\例子视频.mp4" --material-video "D:\素材视频.mp4" --outdir ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\runs\dual-test"
```

双视频自动出片：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_dual_render.ps1" --dual-package ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\runs\dual-test\dual_replica_package.json" --material-video "D:\素材视频.mp4" --outdir ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\runs\render-test"
```

全能爆款候选成片机：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_factory.ps1" -MaterialVideo "D:\素材视频.mp4" -Render
```

可选加参考爆款：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_factory.ps1" -MaterialVideo "D:\素材视频.mp4" -ExampleVideo "D:\例子视频.mp4" -Render
```

`viral_factory.py` 的定位不是保证每条必爆，而是稳定产出“爆款候选片”：

- 先判断题材路线：新闻、体育、机械挑战、教程、产品、游戏、剧情、通用混剪
- 再做视觉扫描：抽帧证据图、场景变化点、黑场、静止画面、候选高光窗口
- 再生成 30 秒、45 秒、60 秒三版候选
- 只使用可用片段，避开自动识别出的偏题片段
- 输出 `viral_factory_manifest.json` 和 `viral_factory_report.md`
- 如果素材太差或可用片段不足，会拒绝硬剪，避免生成垃圾成片

重要限制：

- 大模型按单任务排队使用，不能同时批量并发跑。
- `viral_batch.py` 默认就是一条素材处理完，再处理下一条。
- `viral_factory.py` 已加单任务锁，避免多个任务同时抢同一个大模型。
- 真正批量生产建议流程是：先 `-Fast` 快速筛素材，再对通过的素材逐条深度 `-Render`。
- 每个候选版本会生成爆款评分卡，分数低会先本地自动返工。
- 深度模式下，如果候选评分仍然偏低，会让大模型做一次自检改稿。
- 渲染时会尝试保留原素材声音作为低音量底声，再叠加配音和字幕。
- 成片导出后会自动复看：检查尺寸、时长、音频、黑屏、静止画面，并生成复看抽帧证据图。
- 批量报告会统计每条素材的成片复看通过/有限/拒绝数量。
- 可选构建逐秒帧缓存：默认按 1 FPS 缓存到本地，并按 30 帧一组生成分组清单，给后续大模型逐组看图做准备。

现在这条逐秒看图链路采用的是：

- 每秒抽 1 张独立截图
- 每组只是批次单位，不是拼图
- 默认每组 10 张独立图片
- 大模型按时间顺序逐张看这些独立图片
- 默认就是精看模式，重点盯关卡文字、失败/成功、改装动作和字幕对位
- 可用 `-GroupSize` / `--group-size` 调整每批发多少张
- 可用起止组参数分批补跑，逐步看到全片

只生成方案，不渲染视频：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_factory.ps1" -MaterialVideo "D:\素材视频.mp4"
```

批量筛素材，只出报告：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_batch.ps1" -InputDir "D:\素材文件夹"
```

批量筛素材并直接渲染：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_batch.ps1" -InputDir "D:\素材文件夹" -Render
```

批量时限制只跑前 5 条：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_batch.ps1" -InputDir "D:\素材文件夹" -Limit 5
```

快速筛片模式：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_factory.ps1" -MaterialVideo "D:\素材视频.mp4" -Fast
```

只用本地规则，不调用大模型：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_factory.ps1" -MaterialVideo "D:\素材视频.mp4" -NoLLM
```

提高出片门槛，例如最低 75 分：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_factory.ps1" -MaterialVideo "D:\素材视频.mp4" -Render -MinViralScore 75
```

复用已有分析，避免重复慢扫：

```powershell
powershell -ExecutionPolicy Bypass -File ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\run_viral_factory.ps1" -MaterialVideo "D:\素材视频.mp4" -OutDir ".\AI全自动剪辑\旁路线：复刻分析自动出片工具\runs\某次运行" -ReuseAnalysis -Render
```
