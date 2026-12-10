"""Онлайн-fallback: публичный NUM API Voxlink (без ключа).

Эндпоинт проверен живым запросом: GET http://num.voxlink.ru/get/?num=<номер>
Пример ответа для 79775357577:
  {"code":"977","num":"5357577","full_num":"9775357577",
   "operator":"Т2 МОБАЙЛ","region":"-","region_gar":["Город Москва","Московская область"],
   "inn":"7743895280"}

Используется только для перепроверки, когда офлайн-запись пустая/не найдена
или оператор «-». Работает только с российских IP.
"""
from __future__ import annotations

import logging

import aiohttp

LOGGER = logging.getLogger(__name__)


async def query_voxlink(session: aiohttp.ClientSession, base: str, phone11: str, timeout: float) -> dict | None:
    """Возвращает dict с ключами operator/region/region_gar/inn/code либо None при любой ошибке."""
    url = f"{base.rstrip('/')}/?num={phone11}"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            if resp.status != 200:
                LOGGER.warning("voxlink HTTP %s для %s", resp.status, phone11)
                return None
            data = await resp.json(content_type=None)
    except Exception as exc:  # noqa: BLE001 - тихий fallback на офлайн-базу
        LOGGER.warning("voxlink недоступен (%s): %s", phone11, exc)
        return None
    if not isinstance(data, dict) or not data.get("code"):
        return None
    return data
