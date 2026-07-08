import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ENV_PATH = SCRIPT_DIR / ".env"


def configure_stdio():
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


configure_stdio()


def load_dotenv(path):
    if not os.path.exists(path):
        return
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        os.environ[key.strip()] = value.strip().strip('"').strip("'")


def try_extract_json(text):
    text = (text or '').strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
    start = text.find('{')
    end = text.rfind('}')
    if start >= 0 and end > start:
        text = text[start:end+1]
    return json.loads(text)


def call_llm(payload):
    api_key = os.getenv('REPLICA_LLM_API_KEY', '').strip()
    base_url = os.getenv('REPLICA_LLM_BASE_URL', '').strip().rstrip('/')
    model = os.getenv('REPLICA_LLM_MODEL', '').strip()
    if not (api_key and base_url and model):
        return {'enabled': False, 'used': False, 'reason': 'missing_llm_config'}

    system = (
        '你是一个短视频复刻分析专家。你会根据视频基础信息、音频分析、转写文本和段落拆解，'
        '输出适合实操的复刻分析。必须只返回 JSON。'
    )
    user = (
        '请返回 JSON，包含这些字段：\n'
        'content_summary: 字符串\n'
        'viral_drivers: 字符串数组\n'
        'audio_takeaway: 字符串\n'
        'script_style: 字符串\n'
        'title_ideas: 字符串数组\n'
        'replica_plan: 对象，包含 素材与道具/场地/镜头/节奏/解说/剪辑/分发，每个值为字符串数组\n\n'
        f'输入：\n{json.dumps(payload, ensure_ascii=False)}'
    )
    body = {
        'model': model,
        'temperature': 0.3,
        'messages': [
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': user},
        ]
    }
    req = urllib.request.Request(
        base_url + '/chat/completions',
        data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + api_key,
        },
        method='POST'
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            raw = resp.read().decode('utf-8', 'ignore')
        obj = json.loads(raw)
        content = obj['choices'][0]['message']['content']
        parsed = try_extract_json(content)
        return {
            'enabled': True,
            'used': True,
            'model': model,
            'base_url': base_url,
            'result': parsed,
        }
    except Exception as e:
        return {
            'enabled': True,
            'used': False,
            'model': model,
            'base_url': base_url,
            'reason': str(e),
        }


def to_markdown(report):
    lines = []
    lines.append(f"# {report.get('title', 'LLM增强报告')}")
    lines.append('')
    lines.append('## 内容摘要')
    lines.append(report.get('content_summary', ''))
    lines.append('')
    lines.append('## 看点分析')
    for item in report.get('hook_analysis', []):
        lines.append(f'- {item}')
    lines.append('')
    lines.append('## 音频结论')
    lines.append(report.get('audio_takeaway', ''))
    lines.append('')
    lines.append('## 解说风格')
    lines.append(report.get('script_style', ''))
    lines.append('')
    lines.append('## 复刻建议')
    for section, items in report.get('replica_plan', {}).items():
        lines.append(f'### {section}')
        for item in items:
            lines.append(f'- {item}')
        lines.append('')
    lines.append('## 标题建议')
    for item in report.get('title_ideas', []):
        lines.append(f'- {item}')
    lines.append('')
    llm = report.get('llm', {})
    lines.append('## 模型接入状态')
    lines.append(f"- enabled: {llm.get('enabled')}")
    lines.append(f"- used: {llm.get('used')}")
    if llm.get('model'):
        lines.append(f"- model: {llm.get('model')}")
    if llm.get('used') is False and llm.get('reason'):
        lines.append(f"- reason: {llm.get('reason')}")
    lines.append('')
    return '\n'.join(lines)


def main():
    load_dotenv(os.getenv('REPLICA_ENV_FILE', str(DEFAULT_ENV_PATH)))
    ap = argparse.ArgumentParser(description='Enhance analyzer report with LLM')
    ap.add_argument('report_json')
    args = ap.parse_args()

    path = Path(args.report_json)
    obj = json.loads(path.read_text(encoding='utf-8'))
    payload = {
        'title': obj.get('title'),
        'media_info': obj.get('media_info', {}),
        'classification': obj.get('classification', {}),
        'audio_analysis': {
            'classification': obj.get('audio_analysis', {}).get('classification'),
            'reason': obj.get('audio_analysis', {}).get('reason'),
            'language': obj.get('audio_analysis', {}).get('speech_detection', {}).get('language'),
            'text_preview': obj.get('audio_analysis', {}).get('speech_detection', {}).get('text_preview', ''),
            'segments_preview': obj.get('audio_analysis', {}).get('speech_detection', {}).get('segments_preview', []),
        },
        'segments': obj.get('segments', []),
        'existing_summary': obj.get('content_summary', ''),
        'existing_hooks': obj.get('hook_analysis', []),
        'existing_replica_plan': obj.get('replica_plan', {}),
    }
    llm = call_llm(payload)
    obj['llm'] = llm
    if llm.get('used') and isinstance(llm.get('result'), dict):
        res = llm['result']
        if res.get('content_summary'):
            obj['content_summary'] = res['content_summary']
        if isinstance(res.get('viral_drivers'), list):
            obj['hook_analysis'] = res['viral_drivers']
        if isinstance(res.get('replica_plan'), dict):
            obj['replica_plan'] = res['replica_plan']
        obj['audio_takeaway'] = res.get('audio_takeaway', '')
        obj['script_style'] = res.get('script_style', '')
        obj['title_ideas'] = res.get('title_ideas', [])

    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    md_path = path.with_name('report_llm.md')
    md_path.write_text(to_markdown(obj), encoding='utf-8')
    print(f'OK: {path}')
    print(f'OK: {md_path}')
    print(json.dumps({'llm': obj.get('llm', {}), 'audio_takeaway': obj.get('audio_takeaway', ''), 'script_style': obj.get('script_style', ''), 'title_ideas': obj.get('title_ideas', [])}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
