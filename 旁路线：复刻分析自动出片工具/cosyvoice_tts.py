import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path


DEFAULT_SERVICE_URL = "http://127.0.0.1:50000"
DEFAULT_PROMPT_WAV = Path(r"E:\CV\CosyVoice-fast-new\CosyVoice-fast\asset\zero_shot_prompt.wav")
DEFAULT_PROMPT_TEXT = "希望你以后能够做的比我还好呦。"
DEFAULT_SAMPLE_RATE = 24000


def write_wav_from_pcm(pcm_bytes, out_wav, sample_rate=DEFAULT_SAMPLE_RATE):
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm_bytes)


def request_zero_shot(text, out_wav, service_url, prompt_wav, prompt_text, timeout):
    endpoint = service_url.rstrip("/") + "/inference_zero_shot"
    boundary = "----codex-cosyvoice-boundary"
    fields = {
        "tts_text": text,
        "prompt_text": prompt_text,
    }
    prompt_wav = Path(prompt_wav)
    if not prompt_wav.exists():
        raise FileNotFoundError(f"prompt_wav not found: {prompt_wav}")

    chunks = []
    for name, value in fields.items():
        chunks.extend([
            f"--{boundary}\r\n".encode("utf-8"),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"),
            str(value).encode("utf-8"),
            b"\r\n",
        ])
    chunks.extend([
        f"--{boundary}\r\n".encode("utf-8"),
        b'Content-Disposition: form-data; name="prompt_wav"; filename="prompt.wav"\r\n',
        b"Content-Type: application/octet-stream\r\n\r\n",
        prompt_wav.read_bytes(),
        b"\r\n",
        f"--{boundary}--\r\n".encode("utf-8"),
    ])
    body = b"".join(chunks)
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        pcm = resp.read()
    if not pcm:
        raise RuntimeError("CosyVoice returned empty audio")
    write_wav_from_pcm(pcm, out_wav)
    return {
        "engine": "cosyvoice_zero_shot",
        "service_url": service_url,
        "prompt_wav": str(prompt_wav),
        "prompt_text": prompt_text,
        "sample_rate": DEFAULT_SAMPLE_RATE,
        "bytes": len(pcm),
    }


def main():
    ap = argparse.ArgumentParser(description="CosyVoice FastAPI TTS bridge")
    ap.add_argument("--text", required=True)
    ap.add_argument("--out-wav", required=True)
    ap.add_argument("--service-url", default=os.getenv("COSYVOICE_SERVICE_URL", DEFAULT_SERVICE_URL))
    ap.add_argument("--prompt-wav", default=os.getenv("COSYVOICE_PROMPT_WAV", str(DEFAULT_PROMPT_WAV)))
    ap.add_argument("--prompt-text", default=os.getenv("COSYVOICE_PROMPT_TEXT", DEFAULT_PROMPT_TEXT))
    ap.add_argument("--timeout", type=int, default=int(os.getenv("COSYVOICE_TIMEOUT", "240")))
    args = ap.parse_args()

    try:
        info = request_zero_shot(
            text=args.text,
            out_wav=args.out_wav,
            service_url=args.service_url,
            prompt_wav=args.prompt_wav,
            prompt_text=args.prompt_text,
            timeout=args.timeout,
        )
        print(json.dumps({"ok": True, **info}, ensure_ascii=False))
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        print(json.dumps({"ok": False, "engine": "cosyvoice_zero_shot", "reason": f"service_unavailable: {exc}"}, ensure_ascii=False))
        raise SystemExit(2)
    except Exception as exc:
        print(json.dumps({"ok": False, "engine": "cosyvoice_zero_shot", "reason": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
