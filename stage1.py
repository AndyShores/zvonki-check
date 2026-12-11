"""ЭТАП 1 — нормализация номера и текстовые блоки ответов."""
from __future__ import annotations

import html
import re

# 11 цифр с 7/8, 10 цифр (9xx моб / 3xx,4xx,8xx гор), допускаем 9xx без 7 и форматирование
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?[78][\s(]*[-\s]?)?"          # опциональный 7/8
    r"(9\d{2}|3\d{2}|4\d{2}|8\d{2})"            # код: мобильный 9xx или городской
    r"[\s)-]*[\s]*"
    r"(\d{3})[\s-]*(\d{2})[\s-]*(\d{2})(?!\d)"  # XXX-XX-XX
)

# Подсказки по типовым мобильным DEF-кодам (для незнакомых диапазонов)
PREFIX_HINTS: dict[str, str] = {
    "977": "Москва/МО (Т2/Tele2)",
    "995": "Москва/МО (Т2/Tele2)",
    "980": "Москва/МО и ЦФО (Т2/Tele2)",
    "925": "Москва/МО (МТС)",
    "926": "Москва/МО (МТС)",
    "916": "Москва/МО (МТС)",
    "903": "Москва/МО (МТС)",
    "909": "Москва/МО и ЦФО (МТС)",
    "919": "Москва/МО и Урал (МТС)",
    "921": "Санкт-Петербург и СЗФО (МТС)",
    "931": "Санкт-Петербург и СЗФО",
    "960": "ЦФО (МТС)",
    "978": "Крым (Т2/Tele2)",
    "988": "ЮФО/СКФО (Т2/Tele2)",
    "981": "Санкт-Петербург (Т2/Tele2)",
    "982": "Урал (Т2/Tele2)",
    "983": "Сибирь (Т2/Tele2)",
    "985": "Москва/МО (Т2/Tele2)",
    "989": "Юг (Т2/Tele2)",
    "950": "Вариабельно по РФ (Т2/Tele2)",
    "951": "Юг/Сибирь (Т2/Tele2)",
    "952": "Поволжье/Сибирь",
    "953": "ЦФО",
    "954": "Юг",
    "955": "ЦФО/Поволжье",
    "956": "Поволжье",
    "958": "Север/ЦФО",
    "961": "ЮФО (бывш. СМАРТС)",
    "962": "ЦФО",
    "963": "Москва",
    "964": "Москва",
    "965": "ЦФО (бывш. СМАРТС)",
    "966": "Крым/Юг",
    "967": "Москва",
    "968": "Москва/ЦФО",
    "969": "ЦФО/Север",
    "970": "ЦФО",
    "971": "Северо-Запад",
    "972": "Москва/ЦФО",
    "973": "Поволжье",
    "974": "ЦФО",
    "975": "Ярославль/ЦФО (Т2/Tele2)",
    "976": "ЦФО",
    "987": "Сибирь/Дальний Восток",
    "994": "Москва/МО",
    "999": "Разные регионы (в т.ч. Крым/Севастополь)",
}

DISCLAIMER = (
    "⚠️ Сервис сообщает факты и предположения и <i>не даёт юридическую квалификацию</i>. "
    "Персональные данные не храним: только нормализованный номер и категории меток без ФИО. "
    "Удаление своей метки — командой /удалить &lt;id&gt;."
)

START_TEXT = (
    "👋 <b>Проверка звонка</b>\n\n"
    "Пришлите номер телефона (например +7 977 535-75-77) — скажу, какому оператору и региону "
    "он назначен по официальному плану нумерации, покажу метки пользователей и подсказку по "
    "типовым схемам развода.\n\n"
    "Голосовое или видео с записью разговора — расшифрую и оценю «это развод?» "
    "(бесплатно 3 расшифровки в месяц).\n\n"
    "Команды:\n"
    "• /номер &lt;номер&gt; — быстрые факты без ИИ-вердикта\n"
    "• /поделюсь &lt;номер&gt; &lt;категория&gt; [комментарий] — добавить метку\n"
    "• /мойспам — мои метки, /удалить &lt;id&gt; — удалить\n\n" + DISCLAIMER
)


def normalize_phone(text: str) -> tuple[str | None, str]:
    """Ищет первый телефонный номер. Возвращает (7XXXXXXXXXX или None, остальной текст)."""
    m = _PHONE_RE.search(text)
    if not m:
        return None, text.strip()
    code, p1, p2, p3 = m.group(1), m.group(2), m.group(3), m.group(4)
    phone = "7" + code + p1 + p2 + p3
    if len(phone) != 11:
        return None, text.strip()
    # вырезаем найденное из текста, оставляем комментарии пользователя
    rest = (text[: m.start()] + " " + text[m.end():]).strip()
    return phone, rest


def is_valid_phone(phone: str) -> bool:
    return (
        len(phone) == 11
        and phone.isdigit()
        and phone[0] == "7"
        and phone[1] in "3489"
    )


def escape(text: str) -> str:
    return html.escape(text, quote=False)


def pretty_phone(phone: str) -> str:
    """7 977 535-75-77 (для городских 7 495 123-45-67 тот же шаблон)."""
    return f"+{phone[0]} {phone[1:4]} {phone[4:7]}-{phone[7:9]}-{phone[9:11]}"


def category_hint(phone: str) -> str | None:
    """Подсказка о типовой географии DEF-кода для мобильных 9xx."""
    if phone[1] != "9":
        return None
    return PREFIX_HINTS.get(phone[1:4])


def match_line(match) -> str:
    """Строка фактов по офлайн-индексу (NnkMatch). Пустой/«-» оператор = не назначен."""
    if match is None or not match.found:
        return match_not_found_line()
    parts = [f"Оператор (офлайн-база НДТ): <b>{escape(match.operator)}</b>"]
    if match.inn:
        parts.append(f"ИНН оператора: {escape(match.inn)}")
    geo = match.region if match.region and match.region != "-" else ""
    terr = (match.territory or "").replace("|", " · ")
    if geo:
        parts.append(f"Регион: <b>{escape(geo)}</b>")
    if terr:
        parts.append(f"Территория присвоения: {escape(terr)}")
    parts.append(f"Диапазон: {match.code}{match.range_from}–{match.code}{match.range_to}")
    return "\n".join(parts)


def match_not_found_line() -> str:
    return (
        "В официальном плане нумерации диапазон <b>не найден</b> — номер может быть не назначен "
        "или данные устарели."
    )


def voxlink_line(data: dict) -> str:
    parts = [f"По сервису Voxlink: оператор <b>{escape(str(data.get('operator', '?')))}</b>"]
    gar = data.get("region_gar") or []
    if isinstance(gar, list) and gar:
        parts.append("регион: " + escape(", ".join(str(g) for g in gar)))
    if data.get("inn"):
        parts.append(f"ИНН: {escape(str(data['inn']))}")
    return "; ".join(parts) + "."


def labels_line(stats: list[tuple[str, int]]) -> str:
    if not stats:
        return "Меток пользователей по этому номеру пока нет."
    segs = [f"{escape(cat)} ×{cnt}" for cat, cnt in stats]
    return "Метки пользователей: " + ", ".join(segs) + "."


def build_llm_input(
    phone: str,
    facts_lines: list[str],
    stats: list[tuple[str, int]],
    transcript: str | None,
    user_text: str | None,
) -> str:
    lines = [f"Номер: {pretty_phone(phone)}"]
    lines.extend(facts_lines)
    if stats:
        lines.append("Метки: " + ", ".join(f"{c} x{n}" for c, n in stats))
    else:
        lines.append("Меток нет.")
    if transcript:
        lines.append("Расшифровка разговора: " + transcript[:1500])
    if user_text:
        lines.append("Со слов пользователя: " + user_text[:500])
    return "\n".join(lines)


def md_safe(text: str) -> str:
    """Текст LLM -> безопасный HTML: markdown-акценты -> теги Telegram."""
    import re as _re
    out = escape(text or "")
    out = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out, flags=_re.S)
    out = _re.sub(r"(?<!\*)\*(?!\*)([^\n*]+?)\*(?!\*)", r"<i>\1</i>", out)
    out = _re.sub(r"`([^`\n]+)`", r"<code>\1</code>", out)
    out = _re.sub(r"^#{1,4}\s*", "", out, flags=_re.M)
    return out
