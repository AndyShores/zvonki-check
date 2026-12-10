"""LLM-вердикты через локальный OpenAI-совместимый API (gpt-oss-20b).

Системный промпт с жёстким запретом выдумывать совпадения с базами.
При любой ошибке возвращает None — бот тогда отдаёт шаблонный факт-лист.
"""
from __future__ import annotations

import json
import logging
import re

import aiohttp

LOGGER = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "Ты — аналитик входящих звонков для русскоязычного Telegram-бота. Тебе дают ФАКТЫ: номер, "
    "оператора и регион по официальному плану нумерации, категории крауд-меток пользователей, "
    "иногда текст расшифровки звонка или описание от пользователя.\n"
    "ЖЁСТКИЕ ПРАВИЛА:\n"
    "1) Не выдумывай совпадения с базами, ФИО владельцев номера, точные организации и статистiku — "
    "говори только по переданным фактам. Если данных мало — прямо скажи об этом.\n"
    "2) Не давай юридическую квалификацию и не утверждай, что звонок точно мошеннический.\n"
    "3) Формат: 2–4 предложения по-русски: (а) на что похож звонок по фактам, (б) типовая схема "
    "развода, если она угадывается (например: «из банка» + настойчивость = вброс в «безопасный счёт»; "
    "звонящий «от госуслуг» выманивает код из СМС; «родственник в беде» — классика), (в) что делать: "
    "положить трубку и перезвонить в банк по номеру на обороте карты / в госорган по официальному "
    "номеру, никому не диктовать коды из СМС.\n"
    "4) Без markdown, без списков, только связный текст."
)


async def ask_verdict(
    session: aiohttp.ClientSession,
    url: str,
    model: str,
    api_key: str,
    user_content: str,
    timeout: float,
    max_tokens: int = 500,
) -> str | None:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.3,
        "max_tokens": max_tokens,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        async with session.post(
            url,
            json=payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            if resp.status != 200:
                body = (await resp.text())[:300]
                LOGGER.warning("LLM HTTP %s: %s", resp.status, body)
                return None
            data = await resp.json()
    except Exception as exc:  # noqa: BLE001 - тихий fallback
        LOGGER.warning("LLM недоступен: %s", exc)
        return None
    try:
        content = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        LOGGER.warning("LLM странный ответ: %s", json.dumps(data)[:300])
        return None
    # gpt-oss может отдавать chain-of-thought в отдельном поле reasoning; content берём как есть.
    # Срезаем служебные теги вида <tool_call>... если они попали в content.
    content = re.sub(r"<\|.*?\|>", "", content).strip()
    return content or None
