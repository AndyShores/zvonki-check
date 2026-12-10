"""Гейт 3: генерируем wav 16k mono (синус 1 кГц 2 с + 1 с тишины) и гоняем через transcribe."""
import asyncio
import logging
import math
import struct
import sys
import wave
from pathlib import Path

logging.basicConfig(level=logging.INFO, stream=sys.stdout)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config
from transcribe import Transcriber

RATE = 16000


def make_test_wav(path: Path) -> None:
    n = RATE * 3
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        frames = bytearray()
        for i in range(n):
            if i < RATE * 2:
                v = int(12000 * math.sin(2 * math.pi * 1000 * i / RATE))
            else:
                v = 0
            frames += struct.pack("<h", v)
        wf.writeframes(bytes(frames))


async def main() -> None:
    s = config.load_settings()
    t = Transcriber(s.whisper_model, s.whisper_cache, s.max_voice_seconds)
    wav = s.tmp_dir / "gate3-test.wav"
    make_test_wav(wav)
    print("wav создан:", wav, wav.stat().st_size, "байт")
    text = await t.transcribe(wav)
    print("whisper вернул без падения; текст:", repr(text))
    assert t.ready
    print("GATE3 OK")


if __name__ == "__main__":
    asyncio.run(main())
