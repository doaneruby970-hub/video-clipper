# Universal Replica Analyzer (MVP)

通用复刻分析器第一版，部署在 VPS 上，输入本地视频文件，输出：

- 视频基础信息
- 时间段拆解
- 内容摘要
- 看点/爆点分析
- 复刻建议
- JSON 报告
- Markdown 报告

## 运行方式

```bash
cd /root/universal-replica-analyzer
python3 analyzer.py /path/to/video.mp4
```

可选参数：

```bash
python3 analyzer.py /path/to/video.mp4 --outdir /root/some-report-dir --title "自定义标题"
```

## 输出

默认会在：

```
/root/universal-replica-analyzer/runs/<视频名时间戳>/
```

生成：

- `report.json`
- `report.md`

## 当前 MVP 能力

- 用 ffprobe 获取媒体信息
- 按时长自动切分视频段落
- 基于文件名、时长、画幅、路径做规则化内容判断
- 输出“为什么好看”和“如何复刻”的结构化建议
- 为以后接入抽帧、多模态识别、大模型分析预留结构


## 新增：AI 全自动复刻入口

一键命令：

```bash
cd /root/universal-replica-analyzer
python3 auto_replicate.py "/path/to/video.mp4" --outdir /root/universal-replica-analyzer/runs/your-run --title "你的项目名"
```

产物除了 `report.json` / `report_llm.md` 外，还会额外生成：

- `replica_package.json`：完整复刻包
- `replica_package.md`：人类可读复刻方案
- `storyboard.json`：分镜清单
- `shorts_plan.json`：短视频拆条方案

这个入口面向“输入一个视频 → 自动产出可执行复刻方案”。


## 新增：双视频全自动复刻入口

```bash
cd /root/universal-replica-analyzer
python3 dual_replicate.py   --example-video "/path/to/example.mp4"   --material-video "/path/to/material.mp4"   --outdir /root/universal-replica-analyzer/runs/dual-run   --title "双视频复刻方案"
```

用途：
- `example-video` = 参考爆款/例子视频
- `material-video` = 你已经拍好的素材视频

产物：
- `example_analysis/`：例子视频分析
- `material_analysis/`：素材视频分析
- `dual_replica_package.json`
- `dual_replica_package.md`

这个入口面向“素材视频 + 素材例子视频 缺一不可”的复刻工作流。


## 新增：自动出成片 MVP

```bash
cd /root/universal-replica-analyzer
python3 dual_render.py   --dual-package /root/universal-replica-analyzer/runs/dual-bridge-vs-example/dual_replica_package.json   --material-video "/root/素材大全目录/乐高素材/Test Lv 1 To Lv 6  LEGO CAR On a Narrow CROSS Bridge ｜ FM Lego Technic [hywsePB1pQU].mp4"   --outdir /root/universal-replica-analyzer/runs/dual-bridge-render
```

产物：
- `auto_subtitles.srt`
- `tts_espeak.wav`
- `silent_compilation.mp4`
- `*_auto_render.mp4`
- `render_manifest.json`

说明：
- 这是“自动出成片”的第一版 MVP
- 自动从双视频复刻包里取 `edit_timeline` / `voiceover_script_cn`
- 自动抽取素材片段、拼接、配音、烧字幕、导出成片
