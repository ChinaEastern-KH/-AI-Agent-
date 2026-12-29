# -*- coding: utf-8 -*-
"""OpenVINO GenAI 推理服务（OpenAI 兼容最小实现，供 ai-service 通过 LLM_BASE_URL 切换）。

用法：
  .runtime\\ov-venv\\Scripts\\python.exe ai-service\\llm_finetune\\scripts\\ov_openai_server.py \
      --model ai-service\\llm_finetune\\models\\aiops-qwen3b-ov-int4 --device CPU --threads 8 --port 11435

支持：
  GET  /health                    健康检查（含模型、设备、线程、加载耗时）
  GET  /v1/models                 模型列表
  POST /v1/chat/completions       非流式 + 流式（stream=true 时先整段生成再按字符切片以 SSE 返回）
"""
import argparse
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openvino_genai as ov

LOCK = threading.Lock()
PIPE = None
STATE = {
    "model": "",
    "model_name": "",
    "device": "CPU",
    "threads": 0,
    "load_seconds": 0.0,
    "requests": 0,
}


def build_chatml(messages):
    """按 Qwen2.5-ChatML 模板拼接 messages（与模型 chat_template 保持一致）。"""
    parts = []
    for m in messages or []:
        role = m.get("role") or "user"
        if role == "developer":
            role = "system"
        content = m.get("content")
        if isinstance(content, list):
            # 兼容 [{"type":"text","text":"..."}] 形式
            content = "".join(
                str(item.get("text") or "") if isinstance(item, dict) else str(item)
                for item in content
            )
        if content is None:
            content = ""
        parts.append(f"<|im_start|>{role}\n{content}<|im_end|>\n")
    parts.append("<|im_start|>assistant\n")
    return "".join(parts)


def generate_text(body):
    prompt = build_chatml(body.get("messages") or [])
    max_new_tokens = int(body.get("max_tokens") or body.get("max_completion_tokens") or 900)
    max_new_tokens = max(1, min(max_new_tokens, 2048))
    temperature = body.get("temperature", 0.2)
    try:
        temperature = float(temperature)
    except (TypeError, ValueError):
        temperature = 0.2
    cfg = ov.GenerationConfig()
    cfg.max_new_tokens = max_new_tokens
    if temperature <= 0.01:
        cfg.do_sample = False
    else:
        cfg.do_sample = True
        cfg.temperature = temperature
    t0 = time.perf_counter()
    with LOCK:
        out = PIPE.generate(prompt, cfg)
        STATE["requests"] += 1
    if isinstance(out, str):
        text = out
    else:
        texts = getattr(out, "texts", None)
        text = texts[0] if texts else str(out)
    return text.strip(), prompt, round((time.perf_counter() - t0) * 1000, 1)


def sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        # 保持日志简洁且带时间
        print(f"[{time.strftime('%H:%M:%S')}] " + fmt % args, flush=True)

    def _send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/") == "/health":
            return self._send_json({"status": "ok", **STATE})
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            return self._send_json({
                "object": "list",
                "data": [{
                    "id": STATE["model_name"],
                    "object": "model",
                    "created": int(time.time()),
                    "owned_by": "openvino",
                }],
            })
        return self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
            return self._send_json({"error": "not found"}, 404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            body = json.loads(raw.decode("utf-8"))
        except Exception as e:
            return self._send_json({"error": {"message": f"invalid json: {e}"}}, 400)

        try:
            text, prompt, gen_ms = generate_text(body)
        except Exception as e:
            print(f"[ERROR] generate failed: {e!r}", flush=True)
            return self._send_json({"error": {"message": str(e)}}, 500)

        model = body.get("model") or STATE["model_name"]
        cmpl_id = "chatcmpl-" + uuid.uuid4().hex[:24]
        created = int(time.time())
        prompt_tokens = max(1, len(prompt) // 4)
        completion_tokens = max(1, len(text) // 2)
        print(
            f"[gen] model={model} stream={bool(body.get('stream'))} "
            f"chars={len(text)} gen_ms={gen_ms} max_tokens={body.get('max_tokens')}",
            flush=True,
        )
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            first = {
                "id": cmpl_id, "object": "chat.completion.chunk", "created": created, "model": model,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}],
            }
            self.wfile.write(sse(first))
            step = 8
            for i in range(0, len(text), step):
                chunk = {
                    "id": cmpl_id, "object": "chat.completion.chunk", "created": created, "model": model,
                    "choices": [{"index": 0, "delta": {"content": text[i:i + step]}, "finish_reason": None}],
                }
                self.wfile.write(sse(chunk))
                self.wfile.flush()
                time.sleep(0.005)
            last = {
                "id": cmpl_id, "object": "chat.completion.chunk", "created": created, "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            self.wfile.write(sse(last))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        resp = {
            "id": cmpl_id,
            "object": "chat.completion",
            "created": created,
            "model": model,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }
        return self._send_json(resp)


def main():
    global PIPE
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--model-name", default="aiops-qwen3b-ov-int4")
    ap.add_argument("--device", default=os.environ.get("OV_DEVICE", "CPU"))
    ap.add_argument("--threads", type=int, default=int(os.environ.get("OV_THREADS", "8")))
    ap.add_argument("--port", type=int, default=int(os.environ.get("OV_PORT", "11435")))
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    if not os.path.isdir(args.model):
        raise SystemExit(f"model dir not found: {args.model}")
    t0 = time.perf_counter()
    kwargs = {}
    if args.device.upper() == "CPU":
        kwargs = {"INFERENCE_NUM_THREADS": str(args.threads), "NUM_STREAMS": "1"}
    PIPE = ov.LLMPipeline(args.model, args.device, **kwargs)
    STATE.update({
        "model": os.path.abspath(args.model),
        "model_name": args.model_name,
        "device": args.device,
        "threads": args.threads if args.device.upper() == "CPU" else 0,
        "load_seconds": round(time.perf_counter() - t0, 2),
    })
    print(f"[OK] OpenVINO LLMPipeline ready: {STATE}", flush=True)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[OK] listening http://{args.host}:{args.port}/v1  (health: /health)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()