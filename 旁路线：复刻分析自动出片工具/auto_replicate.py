import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from datetime import datetime

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUNS_DIR = SCRIPT_DIR / "runs"
ANALYZER_SCRIPT = SCRIPT_DIR / "analyzer.py"
LLM_ENHANCE_SCRIPT = SCRIPT_DIR / "llm_enhance.py"


def configure_stdio():
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


configure_stdio()


def run(cmd, check=True):
    p = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p.stdout, p.stderr, p.returncode


def format_minutes(seconds):
    seconds = float(seconds or 0)
    mins = int(seconds // 60)
    secs = int(round(seconds % 60))
    return f"{mins}分{secs:02d}秒"


def feasibility_level(score):
    if score >= 85:
        return '高'
    if score >= 65:
        return '中高'
    if score >= 45:
        return '中'
    return '低'


def compute_feasibility(report):
    score = 60
    reasons = []
    audio_cls = report.get('audio_analysis', {}).get('classification')
    duration = float(report.get('media_info', {}).get('duration_seconds') or 0)
    hooks = report.get('hook_analysis', [])
    category = report.get('classification', {}).get('predicted_category', '')

    if category in ('lego_mechanical_challenge', 'generic_short_video'):
        score += 10
        reasons.append('题材依赖结构和机制演示，可复制性较高')
    if audio_cls in ('speech_or_mixed', 'some_speech'):
        score += 8
        reasons.append('解说逻辑可提炼并改写，不依赖唯一真人出镜')
    if duration >= 480:
        score += 6
        reasons.append('长视频可拆成多个高潮切片，内容资产利用率高')
    if len(hooks) >= 5:
        score += 6
        reasons.append('看点清晰，便于拆成关卡和节奏模板')

    hard_points = [
        '关卡必须设计出明显递进关系，不能只是重复过桥',
        '每次改装最好只改一个变量，否则观众看不懂因果',
        '需要保留足够失败镜头，否则升级流的爽感不足',
        '解说要撑住节奏，不能只是静音摆拍',
    ]

    cost = {
        '道具成本': '中等偏低',
        '拍摄难度': '中等',
        '剪辑难度': '中等',
        '解说要求': '中高',
    }

    score = max(0, min(100, score))
    return {
        'score': score,
        'level': feasibility_level(score),
        'summary': f"该视频可复刻性{feasibility_level(score)}，重点在关卡设计、变量改装和解说节奏，不在高成本特效。",
        'reasons': reasons,
        'hard_points': hard_points,
        'cost_profile': cost,
    }


def build_shoot_plan(report):
    title = report.get('title', '')
    ideas = report.get('title_ideas', [])
    plan = {
        '项目名': title,
        '推荐成片结构': [
            '开头 3 秒：直接上最高难度失败/险些掉桥镜头做钩子',
            '回到 Lv1：交代规则、车辆原始配置、目标关卡总数',
            'Lv1-Lv3：快速建立关卡逻辑和基础能力',
            'Lv4-Lv5：放大失败、停顿、改装细节，拉高悬念',
            'Lv6：最强形态冲关，多角度记录最终结果',
            '结尾：总结哪次改装最关键，并预告下一轮挑战',
        ],
        '拍摄清单': [
            '桥面全景俯拍 1 条',
            '车辆低机位贴地行进镜头 每关至少 1 条',
            '失败特写（掉桥/打滑/卡住）每关尽量保留',
            '改装过程俯拍 + 手部近景',
            '升级前后同机位对比镜头',
            '最终过关镜头至少三机位或三次补拍',
        ],
        '每关脚本模板': [
            '介绍本关难点',
            '第一次挑战',
            '失败复盘',
            '只改一个关键变量',
            '再次挑战',
            '结果总结',
        ],
        '标题建议': ideas[:5],
    }
    return plan


def build_narration_script(report):
    audio_takeaway = report.get('audio_takeaway', '')
    script_style = report.get('script_style', '')
    return {
        '风格定位': script_style or '热血解说 + 吐槽 + 拟人化',
        '音频策略': audio_takeaway or '建议保留解说，不要只放背景音乐。',
        '开场模板': [
            '今天让这辆乐高小车挑战 6 级窄桥，最后一关几乎不可能过。',
            '先别看它现在这么猛，刚才它在这儿翻得很惨。',
        ],
        '失败复盘模板': [
            '问题不是动力不够，而是轮胎太窄，重心也不稳。',
            '这一关失败得很明显：抓地够了，但桥面容错太低。',
        ],
        '改装模板': [
            '这次我们只改一个变量：把窄轮换成宽轮。',
            '底盘再抬一点点，看看这次能不能稳住。',
        ],
        '成功模板': [
            '过了！这次终于稳住了，关键就是刚才那一个改动。',
            '这辆车终于把最难的一关拿下了。',
        ],
    }


def build_storyboard(report):
    return [
        {'scene': 1, 'goal': '开场钩子', 'shot': 'Lv6 险些掉桥的低机位特写', 'duration_sec': 3},
        {'scene': 2, 'goal': '建立规则', 'shot': '俯拍展示 Lv1-Lv6 全桥结构', 'duration_sec': 12},
        {'scene': 3, 'goal': '展示原始能力', 'shot': 'Lv1-Lv2 快速通关', 'duration_sec': 45},
        {'scene': 4, 'goal': '第一次明显失败', 'shot': 'Lv3 或 Lv4 失衡翻车慢放', 'duration_sec': 20},
        {'scene': 5, 'goal': '改装说明', 'shot': '工作台俯拍换轮胎/调整底盘', 'duration_sec': 30},
        {'scene': 6, 'goal': '升级验证', 'shot': '同机位重跑对比', 'duration_sec': 25},
        {'scene': 7, 'goal': '最终高潮', 'shot': 'Lv6 多角度完整闯关', 'duration_sec': 60},
        {'scene': 8, 'goal': '收尾总结', 'shot': '展示升级前后配置与结果', 'duration_sec': 20},
    ]


def build_shorts_plan(report):
    titles = report.get('title_ideas', [])
    return {
        'short_1': {
            'topic': '最高难度失败翻车',
            'hook': '桥只有 3cm 宽，这辆乐高车直接翻了',
            'length_sec': 25,
        },
        'short_2': {
            'topic': '只改一个轮胎后的逆袭',
            'hook': '我只换了一个零件，它居然就过桥了',
            'length_sec': 30,
        },
        'short_3': {
            'topic': 'Lv1 到 Lv6 压缩版',
            'hook': '6 级窄桥，最后一关最离谱',
            'length_sec': 35,
        },
        'title_pool': titles[:5],
    }


def render_md(package):
    r = package['report']
    f = package['feasibility']
    s = package['shoot_plan']
    n = package['narration']
    sb = package['storyboard']
    sh = package['shorts_plan']
    lines = []
    lines.append(f"# {r.get('title', '自动复刻方案')}")
    lines.append('')
    lines.append('## 一、复刻可行性')
    lines.append(f"- 分数：{f['score']}/100")
    lines.append(f"- 等级：{f['level']}")
    lines.append(f"- 结论：{f['summary']}")
    lines.append('')
    lines.append('### 可复刻原因')
    for x in f['reasons']:
        lines.append(f"- {x}")
    lines.append('')
    lines.append('### 主要难点')
    for x in f['hard_points']:
        lines.append(f"- {x}")
    lines.append('')
    lines.append('## 二、怎么拍')
    for x in s['推荐成片结构']:
        lines.append(f"- {x}")
    lines.append('')
    lines.append('### 拍摄清单')
    for x in s['拍摄清单']:
        lines.append(f"- {x}")
    lines.append('')
    lines.append('## 三、解说模板')
    lines.append(f"- 风格：{n['风格定位']}")
    lines.append(f"- 音频策略：{n['音频策略']}")
    lines.append('')
    for section in ['开场模板', '失败复盘模板', '改装模板', '成功模板']:
        lines.append(f"### {section}")
        for x in n[section]:
            lines.append(f"- {x}")
        lines.append('')
    lines.append('## 四、分镜清单')
    for item in sb:
        lines.append(f"- 场景{item['scene']}｜目标：{item['goal']}｜镜头：{item['shot']}｜建议时长：{item['duration_sec']}秒")
    lines.append('')
    lines.append('## 五、短视频拆条')
    for key in ['short_1', 'short_2', 'short_3']:
        item = sh[key]
        lines.append(f"- {item['topic']}：{item['hook']}（约{item['length_sec']}秒）")
    lines.append('')
    lines.append('## 六、标题建议')
    for x in s['标题建议']:
        lines.append(f"- {x}")
    lines.append('')
    lines.append('## 七、基础信息')
    lines.append(f"- 视频时长：{format_minutes(r.get('media_info', {}).get('duration_seconds', 0))}")
    lines.append(f"- 音频判定：{r.get('audio_analysis', {}).get('classification')}")
    lines.append(f"- 大模型：{r.get('llm', {}).get('model')}")
    lines.append('')
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description='Auto Replicator: analyze video and generate executable replica package')
    ap.add_argument('video', help='本地视频文件路径')
    ap.add_argument('--outdir', default='')
    ap.add_argument('--title', default='')
    args = ap.parse_args()

    root = Path(args.outdir) if args.outdir else DEFAULT_RUNS_DIR / ('auto-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
    root.mkdir(parents=True, exist_ok=True)

    analyzer_cmd = [sys.executable, str(ANALYZER_SCRIPT), args.video, '--outdir', str(root)]
    if args.title:
        analyzer_cmd.extend(['--title', args.title])
    run(analyzer_cmd)
    run([sys.executable, str(LLM_ENHANCE_SCRIPT), str(root / 'report.json')])

    report = json.loads((root / 'report.json').read_text(encoding='utf-8'))
    package = {
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'report': report,
        'feasibility': compute_feasibility(report),
        'shoot_plan': build_shoot_plan(report),
        'narration': build_narration_script(report),
        'storyboard': build_storyboard(report),
        'shorts_plan': build_shorts_plan(report),
    }

    (root / 'replica_package.json').write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding='utf-8')
    (root / 'replica_package.md').write_text(render_md(package), encoding='utf-8')
    (root / 'storyboard.json').write_text(json.dumps(package['storyboard'], ensure_ascii=False, indent=2), encoding='utf-8')
    (root / 'shorts_plan.json').write_text(json.dumps(package['shorts_plan'], ensure_ascii=False, indent=2), encoding='utf-8')

    print(f'OK: {root / "report.json"}')
    print(f'OK: {root / "report_llm.md"}')
    print(f'OK: {root / "replica_package.json"}')
    print(f'OK: {root / "replica_package.md"}')


if __name__ == '__main__':
    main()
