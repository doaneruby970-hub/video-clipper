import argparse
import json
import os
import subprocess
import sys
import urllib.request
import re
from pathlib import Path
from datetime import datetime

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ENV_PATH = SCRIPT_DIR / ".env"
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


def load_dotenv(path):
    if not os.path.exists(path):
        return
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        os.environ[k.strip()] = v.strip().strip('"').strip("'")


def call_llm_json(system, user):
    api_key = os.getenv('REPLICA_LLM_API_KEY', '').strip()
    base_url = os.getenv('REPLICA_LLM_BASE_URL', '').strip().rstrip('/')
    model = os.getenv('REPLICA_LLM_MODEL', '').strip()
    if not (api_key and base_url and model):
        return {'enabled': False, 'used': False, 'reason': 'missing_llm_config'}
    body = {
        'model': model,
        'temperature': 0.2,
        'messages': [
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': user},
        ]
    }
    req = urllib.request.Request(
        base_url + '/chat/completions',
        data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
        headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + api_key},
        method='POST'
    )
    try:
        with urllib.request.urlopen(req, timeout=240) as resp:
            raw = resp.read().decode('utf-8', 'ignore')
        obj = json.loads(raw)
        content = obj['choices'][0]['message']['content'].strip()
        if content.startswith('```'):
            content = re.sub(r'^```(?:json)?\s*', '', content)
            content = re.sub(r'\s*```$', '', content)
        start = content.find('{')
        end = content.rfind('}')
        if start >= 0 and end > start:
            content = content[start:end+1]
        parsed = json.loads(content)
        return {'enabled': True, 'used': True, 'model': model, 'base_url': base_url, 'result': parsed}
    except Exception as e:
        return {'enabled': True, 'used': False, 'model': model, 'base_url': base_url, 'reason': str(e)}


def analyze_to_dir(video, outdir, title, reuse_if_exists=False):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    report_json = outdir / 'report.json'
    if reuse_if_exists and report_json.exists():
        return json.loads(report_json.read_text(encoding='utf-8'))
    run([sys.executable, str(ANALYZER_SCRIPT), video, '--outdir', str(outdir), '--title', title])
    run([sys.executable, str(LLM_ENHANCE_SCRIPT), str(report_json)])
    return json.loads(report_json.read_text(encoding='utf-8'))


def build_payload(example_report, material_report):
    return {
        'example_video': {
            'title': example_report.get('title'),
            'media_info': example_report.get('media_info', {}),
            'structure_confidence': example_report.get('structure_confidence'),
            'content_warnings': example_report.get('content_warnings', []),
            'content_summary': example_report.get('content_summary', ''),
            'hook_analysis': example_report.get('hook_analysis', []),
            'audio_takeaway': example_report.get('audio_takeaway', ''),
            'script_style': example_report.get('script_style', ''),
            'replica_plan': example_report.get('replica_plan', {}),
            'segments': example_report.get('segments', []),
            'transcript_timeline_samples': example_report.get('transcript', {}).get('timeline_samples', []),
        },
        'material_video': {
            'title': material_report.get('title'),
            'media_info': material_report.get('media_info', {}),
            'structure_confidence': material_report.get('structure_confidence'),
            'content_warnings': material_report.get('content_warnings', []),
            'content_summary': material_report.get('content_summary', ''),
            'hook_analysis': material_report.get('hook_analysis', []),
            'audio_takeaway': material_report.get('audio_takeaway', ''),
            'script_style': material_report.get('script_style', ''),
            'segments': material_report.get('segments', []),
            'transcript_timeline_samples': material_report.get('transcript', {}).get('timeline_samples', []),
        }
    }


def llm_match(example_report, material_report):
    payload = build_payload(example_report, material_report)
    system = (
        '你是一个短视频/长视频复刻总导演。'
        '现在有两个输入：example_video=参考爆款例子视频，material_video=创作者已经拍好的素材视频。'
        '你的任务不是重复分析，而是做“匹配、缺口判断、执行方案”。'
        '如果 material_video 给了 content_warnings 或 structure_confidence=low，'
        '你必须优先判断“哪些时间段还能用、哪些时间段不要碰”，'
        '绝对不能把整条素材默认当成一条连续、单一、稳定的挑战主线。'
        '只返回 JSON。'
    )
    user = (
        '请返回 JSON，必须包含这些字段：\n'
        'overall_judgement: 字符串，判断素材能否复刻例子视频\n'
        'match_score: 0-100 数字\n'
        'material_main_story_spans: 数组，每项包含 start/end/label/reason，表示素材里真正建议使用的主线时间段\n'
        'excluded_spans: 数组，每项包含 start/end/reason，表示不要自动出片使用的时间段\n'
        'structure_mapping: 数组，每项包含 example_part/material_part/match_status/use_strategy\n'
        'reusable_materials: 字符串数组\n'
        'missing_shots: 字符串数组\n'
        'reshoot_plan: 字符串数组\n'
        'edit_timeline: 字符串数组\n'
        'voiceover_script_cn: 字符串数组，按段落给中文解说稿\n'
        'subtitle_style: 对象，包含 max_chars_per_line/max_lines/tone\n'
        'tts_plan: 对象，包含 voice_style/pacing/opening/middle/climax/ending\n'
        'shorts_cut_plan: 字符串数组\n'
        'risks: 字符串数组\n\n'
        f'输入数据：\n{json.dumps(payload, ensure_ascii=False)}'
    )
    return call_llm_json(system, user)


def render_md(pkg):
    m = pkg['match_result']
    lines = []
    lines.append(f"# {pkg['title']}")
    lines.append('')
    lines.append('## 一、总判断')
    lines.append(f"- 结论：{m.get('overall_judgement','')}")
    lines.append(f"- 匹配分：{m.get('match_score','')}/100")
    lines.append('')
    if m.get('material_main_story_spans'):
        lines.append('## 二、素材主线可用区间')
        for item in m.get('material_main_story_spans', []):
            lines.append(
                f"- {item.get('start','')} - {item.get('end','')}｜{item.get('label','')}｜原因：{item.get('reason','')}"
            )
        lines.append('')
    if m.get('excluded_spans'):
        lines.append('## 三、明确排除区间')
        for item in m.get('excluded_spans', []):
            lines.append(
                f"- {item.get('start','')} - {item.get('end','')}｜原因：{item.get('reason','')}"
            )
        lines.append('')
    lines.append('## 四、结构映射')
    for item in m.get('structure_mapping', []):
        lines.append(f"- 例子段：{item.get('example_part','')}｜素材段：{item.get('material_part','')}｜状态：{item.get('match_status','')}｜策略：{item.get('use_strategy','')}")
    lines.append('')
    lines.append('## 五、可复用素材')
    for x in m.get('reusable_materials', []):
        lines.append(f"- {x}")
    lines.append('')
    lines.append('## 六、缺失镜头')
    for x in m.get('missing_shots', []):
        lines.append(f"- {x}")
    lines.append('')
    lines.append('## 七、补拍计划')
    for x in m.get('reshoot_plan', []):
        lines.append(f"- {x}")
    lines.append('')
    lines.append('## 八、剪辑时间线')
    for x in m.get('edit_timeline', []):
        lines.append(f"- {x}")
    lines.append('')
    lines.append('## 九、中文解说稿')
    for i, x in enumerate(m.get('voiceover_script_cn', []), 1):
        lines.append(f"- 第{i}段：{x}")
    lines.append('')
    tts = m.get('tts_plan', {})
    if m.get('subtitle_style'):
        lines.append('## 十、字幕风格')
        for k, v in m.get('subtitle_style', {}).items():
            lines.append(f"- {k}: {v}")
        lines.append('')
    lines.append('## 十一、TTS 配音计划')
    for k in ['voice_style', 'pacing', 'opening', 'middle', 'climax', 'ending']:
        if k in tts:
            lines.append(f"- {k}: {tts.get(k)}")
    lines.append('')
    lines.append('## 十二、Shorts 拆条')
    for x in m.get('shorts_cut_plan', []):
        lines.append(f"- {x}")
    lines.append('')
    lines.append('## 十三、风险')
    for x in m.get('risks', []):
        lines.append(f"- {x}")
    lines.append('')
    return '\n'.join(lines)


def main():
    load_dotenv(os.getenv('REPLICA_ENV_FILE', str(DEFAULT_ENV_PATH)))
    ap = argparse.ArgumentParser(description='Dual-video auto replicator')
    ap.add_argument('--example-video', required=False, help='例子视频路径')
    ap.add_argument('--material-video', required=False, help='素材视频路径')
    ap.add_argument('--example-report', default='', help='已存在的例子 report.json')
    ap.add_argument('--material-report', default='', help='已存在的素材 report.json')
    ap.add_argument('--outdir', required=True)
    ap.add_argument('--title', default='双视频全自动复刻方案')
    ap.add_argument('--reuse', action='store_true')
    args = ap.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    if args.example_report:
        example_report = json.loads(Path(args.example_report).read_text(encoding='utf-8'))
        example_report_path = str(Path(args.example_report).resolve())
    else:
        if not args.example_video:
            raise SystemExit('缺少 --example-video 或 --example-report')
        example_dir = outdir / 'example_analysis'
        example_report = analyze_to_dir(args.example_video, example_dir, '例子视频分析', reuse_if_exists=args.reuse)
        example_report_path = str((example_dir / 'report.json').resolve())

    if args.material_report:
        material_report = json.loads(Path(args.material_report).read_text(encoding='utf-8'))
        material_report_path = str(Path(args.material_report).resolve())
    else:
        if not args.material_video:
            raise SystemExit('缺少 --material-video 或 --material-report')
        material_dir = outdir / 'material_analysis'
        material_report = analyze_to_dir(args.material_video, material_dir, '素材视频分析', reuse_if_exists=args.reuse)
        material_report_path = str((material_dir / 'report.json').resolve())

    match = llm_match(example_report, material_report)
    package = {
        'title': args.title,
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'example_video': args.example_video,
        'material_video': args.material_video,
        'example_report_path': example_report_path,
        'material_report_path': material_report_path,
        'llm': match,
        'match_result': match.get('result', {}) if match.get('used') else {},
    }

    (outdir / 'dual_replica_package.json').write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding='utf-8')
    (outdir / 'dual_replica_package.md').write_text(render_md(package), encoding='utf-8')
    print(f'OK: {outdir / "dual_replica_package.json"}')
    print(f'OK: {outdir / "dual_replica_package.md"}')


if __name__ == '__main__':
    main()
