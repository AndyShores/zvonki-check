"""Гейт 4: живой вызов gptoss20b — короткий промпт, непустой ответ."""
import asyncio
import sys
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config
import verdict


async def main() -> None:
    s = config.load_settings()
    async with aiohttp.ClientSession() as http:
        out = await verdict.ask_verdict(
            http, s.llm_url, s.llm_model, s.llm_api_key,
            "Номер 7 977 535-75-77, оператор Т2 МОБАЙЛ, Москва/МО, метки: «мошенничество x1». "
            "Звонящий представлялся службой безопасности банка и просил перевести деньги "
            "на безопасный счёт. Что это и что делать?",
            s.llm_timeout,
        )
    print("LLM answer:", repr(out))
    assert out and len(out) > 40, "пустой/слишком короткий ответ"
    print("GATE4 OK")


if __name__ == "__main__":
    asyncio.run(main())
