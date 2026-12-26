"""Local speech-to-text for the web UI, backed by faster-whisper on CPU.

The model is loaded lazily on first use so the web UI starts instantly.
Runs fully offline on CPU (int8) — it never touches the GPU shared with
the coding model.
"""

import os
import tempfile
import threading

_model = None
_model_lock = threading.Lock()

# Browser MediaRecorder output -> file extension faster-whisper/av can decode
_EXT_BY_MIME = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mp4": ".mp4",
    "audio/mpeg": ".mp3",
}


def _load():
    global _model
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel

            name = os.environ.get("AGENT_STT_MODEL", "small")
            _model = WhisperModel(name, device="cpu", compute_type="int8")
    return _model


def transcribe(audio_bytes: bytes, mime: str = "") -> str:
    """Transcribe an audio blob to text. Blocks — call via to_thread."""
    if not audio_bytes:
        return ""
    ext = _EXT_BY_MIME.get(mime.split(";")[0].strip().lower(), ".webm")
    model = _load()
    fd, path = tempfile.mkstemp(suffix=ext, prefix="stt_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(audio_bytes)
        segments, _ = model.transcribe(path, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
