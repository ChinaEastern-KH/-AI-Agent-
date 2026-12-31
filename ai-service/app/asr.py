# -*- coding: utf-8 -*-
"""语音上报 ASR：faster-whisper 本地 CPU 推理（int8 量化）+ 领域提示词 + 繁体→简体转换。

模型：faster-whisper 的 base 多语种模型（约 145MB），缓存在 ai-service/models/whisper；
首次加载约 2~5 秒（进程内常驻，后续请求复用）；6 秒左右的语音在 8 线程 CPU 上约 1~2 秒转写。
"""
import logging
import os
import tempfile
import threading
import time
from typing import Any, Dict, Optional

from .config import settings

logger = logging.getLogger("aiops.asr")

DEFAULT_DOMAIN_PROMPT = (
    "以下是普通话设备运维故障描述，请用简体中文输出：空压机、离心泵、数控车床、数控铣床、皮带输送机、"
    "注塑机、冷却塔、冷水机组、布袋除尘器、配电柜、机器人、排气温度过高、振动、轴承、漏油、异响、报警、停机、维修。"
)

_lock = threading.Lock()
_model = None
_engine_name = None
_load_error: Optional[str] = None


def _get_model():
    global _model, _engine_name, _load_error
    if _model is not None:
        return _model
    with _lock:
        if _model is not None:
            return _model
        if not settings.asr_enabled:
            raise RuntimeError("ASR 未启用（ASR_ENABLED=false）")
        try:
            from faster_whisper import WhisperModel

            os.makedirs(settings.asr_model_dir, exist_ok=True)
            t0 = time.time()
            model_kwargs = dict(
                device="cpu",
                compute_type="int8",
                download_root=settings.asr_model_dir,
                cpu_threads=max(2, min(8, (os.cpu_count() or 4))),
            )
            # 离线/弱网：只读本地缓存，不联网下载权重（缺失时立即抛错，由接口返回 503 提示）
            if getattr(settings, "asr_local_only", True):
                model_kwargs["local_files_only"] = True
            _model = WhisperModel(settings.asr_model, **model_kwargs)
            _engine_name = f"faster-whisper:{settings.asr_model}-int8"
            _load_error = None
            logger.info("ASR 模型加载完成：%s（%.1fs）", _engine_name, time.time() - t0)
            return _model
        except Exception as e:
            _load_error = str(e)
            logger.exception("ASR 模型加载失败：%s", e)
            raise RuntimeError(f"ASR 模型加载失败：{e}")


def asr_status() -> Dict[str, Any]:
    return {
        "enabled": bool(settings.asr_enabled),
        "model": settings.asr_model,
        "engine": _engine_name or f"faster-whisper:{settings.asr_model}-int8",
        "loaded": _model is not None,
        "error": _load_error,
    }


def _to_simplified(text: str) -> str:
    try:
        from zhconv import convert
        return convert(text, "zh-cn")
    except Exception:
        return text


def transcribe_bytes(data: bytes, filename: str = "voice.wav", prompt: str = "",
                     language: Optional[str] = None) -> Dict[str, Any]:
    """把音频字节转写成文本；filename 后缀用于选择解码器（wav/mp3/m4a/webm/ogg 等均可）。"""
    if not data:
        raise ValueError("音频内容为空")
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("音频文件不能超过 20MB")
    model = _get_model()
    suffix = os.path.splitext(filename or "")[1].lower()
    if suffix not in (".wav", ".mp3", ".m4a", ".webm", ".ogg", ".oga", ".flac", ".aac", ".amr", ".silk", ".opus"):
        suffix = ".wav"
    fd, tmp = tempfile.mkstemp(prefix="asr_", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        t0 = time.time()
        init_prompt = DEFAULT_DOMAIN_PROMPT + ((" " + prompt.strip()) if prompt and prompt.strip() else "")
        segments, info = model.transcribe(
            tmp,
            language=(language or settings.asr_language or "zh"),
            beam_size=1,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
            initial_prompt=init_prompt,
            condition_on_previous_text=False,
        )
        raw = "".join(seg.text for seg in segments).strip()
        text = _to_simplified(raw)
        # 去掉中文之间 whisper 偶发的多余空格
        if text and language != "en":
            import re
            text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
        return {
            "text": text,
            "engine": _engine_name or f"faster-whisper:{settings.asr_model}-int8",
            "audioSeconds": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "durationMs": int((time.time() - t0) * 1000),
        }
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass