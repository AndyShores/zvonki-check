"""Распознавание речи: PyAV конвертит .oga/.ogg/.mp4/.mp3 в mono PCM16 16 кГц (wav),
дальше faster-whisper small (CPU, int8) из локального HF-кэша (HF_HUB_OFFLINE=1).

faster-whisper умеет читать ogg/opus сам (через PyAV), но явный перевод в wav
нужен для обрезки первых ~90 секунд и предсказуемости на Windows.
"""
from __future__ import annotations

import asyncio
import logging
import os
import wave
from pathlib import Path

import numpy as np

LOGGER = logging.getLogger(__name__)

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

TARGET_RATE = 16000


class TranscriptionError(RuntimeError):
    pass


class Transcriber:
    def __init__(self, model_name: str, download_root: Path, max_seconds: int):
        self._model_name = model_name
        self._download_root = Path(download_root)
        self._max_seconds = max_seconds
        self._model = None
        self._load_lock = asyncio.Lock()
        self._busy = asyncio.Lock()

    @property
    def ready(self) -> bool:
        return self._model is not None

    async def ensure_model(self):
        if self._model is not None:
            return self._model
        async with self._load_lock:
            if self._model is not None:
                return self._model
            try:
                self._model = await asyncio.to_thread(self._load_sync)
            except Exception as exc:  # noqa: BLE001
                raise TranscriptionError(f"Не удалось загрузить модель Whisper: {exc}") from exc
            LOGGER.info("Whisper %s загружен", self._model_name)
            return self._model

    def _load_sync(self):
        from faster_whisper import WhisperModel

        return WhisperModel(
            self._model_name,
            device="cpu",
            compute_type="int8",
            download_root=str(self._download_root),
            local_files_only=True,
        )

    def _convert_sync(self, src: Path) -> Path:
        """Конвертация в wav 16 кГц mono с обрезкой по max_seconds."""
        import av

        limit = self._max_seconds
        out_path = src.with_suffix(".wav")
        frames: list[np.ndarray] = []
        total = 0.0
        try:
            with av.open(str(src)) as container:
                stream = next((s for s in container.streams if s.type == "audio"), None)
                if stream is None:
                    raise TranscriptionError("В файле нет аудиодорожки")
                resampler = av.audio.resampler.AudioResampler(
                    format="s16", layout="mono", rate=TARGET_RATE
                )
                for frame in container.decode(stream):
                    for rf in resampler.resample(frame):
                        arr = rf.to_ndarray()
                        frames.append(arr.reshape(-1))
                        total += len(arr.reshape(-1)) / TARGET_RATE
                    if total >= limit:
                        break
                # добить possible pending samples of resampler
                for rf in resampler.resample(None) or []:
                    frames.append(rf.to_ndarray().reshape(-1))
        except TranscriptionError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TranscriptionError(f"Не удалось декодировать аудио: {exc}") from exc

        if not frames:
            pcm = np.zeros(1, dtype=np.int16)
        else:
            pcm = np.concatenate(frames)
            maxn = limit * TARGET_RATE
            if len(pcm) > maxn:
                pcm = pcm[:maxn]
        with wave.open(str(out_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_RATE)
            wf.writeframes(pcm.tobytes())
        return out_path

    async def transcribe(self, src: Path) -> str:
        model = await self.ensure_model()
        async with self._busy:
            wav = await asyncio.to_thread(self._convert_sync, src)
            try:
                text = await asyncio.to_thread(self._transcribe_sync, model, wav)
            finally:
                try:
                    wav.unlink(missing_ok=True)
                except OSError:
                    pass
        return text

    def _transcribe_sync(self, model, wav: Path) -> str:
        segments, _info = model.transcribe(
            str(wav),
            language="ru",
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        parts = [s.text.strip() for s in segments if s.text.strip()]
        return " ".join(parts)
