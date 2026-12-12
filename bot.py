"""Telegram-бот «Проверка звонка» (ЭТАП 1).

Telegram — только через SOCKS5 (AiohttpSession с proxy). LLM и Voxlink — прямой HTTP.
TEST=1 в окружении: проверить getMe через прокси и выйти, long-polling не запускать.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import sys
import uuid
from pathlib import Path

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

import db as dbmod
import nnk
import stage1
import verdict as verdictmod
from config import load_settings
from transcribe import Transcriber, TranscriptionError
from voxlink import query_voxlink

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class RetryingSession(AiohttpSession):
    """SOCKS5-прокси нестабилен: повторяем сетевые сбои Telegram API."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.proxy is not None:
            # Telegram за SOCKS5: резолвим имя локально и идём по IPv4.
            # Иначе aiohttp-socks уходит в remote DNS и на srv висит до таймаута.
            self._connector_init.setdefault("rdns", False)
            self._connector_init.setdefault("family", socket.AF_INET)

    async def make_request(self, bot, method, timeout=None):
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                return await super().make_request(bot, method, timeout)
            except TelegramNetworkError as exc:
                last_err = exc
                await asyncio.sleep(1.0 + attempt)
        raise last_err  # type: ignore[misc]


PROJECT_ROOT = Path(__file__).resolve().parent
PID_FILE = PROJECT_ROOT / "zvonki.pid"


def setup_logging() -> None:
    if sys.stderr is None:  # запуск через pythonw.exe
        log_file = PROJECT_ROOT / "logs" / "bot.log"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, filename=str(log_file), encoding="utf-8")
    else:
        logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, stream=sys.stderr)


LOGGER = logging.getLogger("zvonki")


class App:
    def __init__(self):
        self.s = load_settings()
        self.db = dbmod.DB(self.s.db_path)
        self.index: nnk.NnkIndex | None = None
        self.transcriber = Transcriber(self.s.whisper_model, self.s.whisper_cache, self.s.max_voice_seconds)
        self.http = aiohttp.ClientSession()  # прямой HTTP без прокси (LLM, voxlink)
        self.bot = Bot(
            token=self.s.bot_token,
            session=RetryingSession(proxy=self.s.proxy),
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        self.dp = Dispatcher()
        self._register()

    async def close(self):
        await self.http.close()
        try:
            await self.bot.session.close()
        except Exception:  # noqa: BLE001
            pass
        self.db.close()

    # ---------- вспомогательное ----------
    def _limited(self, message: Message) -> bool:
        if not self.db.allow(message.from_user.id, self.s.rate_limit_per_minute):
            return True
        return False

    async def _facts(self, phone: str) -> tuple[list[str], str]:
        """Возвращает (строки фактов для LLM, HTML-блок для пользователя)."""
        facts: list[str] = []
        html_lines: list[str] = []
        match = nnk.lookup(self.index, phone)
        offline_ok = match is not None and match.found
        html_lines.append(f"<b>{stage1.pretty_phone(phone)}</b>")
        line = stage1.match_line(match)
        html_lines.append(line)
        if offline_ok and match:
            facts.append(
                f"Оператор по плану нумерации: {match.operator}"
                + (f", ИНН {match.inn}" if match.inn else "")
            )
            geo = match.region if match.region and match.region != "-" else match.territory.replace("|", ", ")
            if geo:
                facts.append(f"Регион/территория: {geo}")
        else:
            facts.append("По официальному плану нумерации диапазон не найден (возможен не назначенный номер).")
        # voxlink: перепроверка, если офлайн пусто/оператор «-» или мобильный нестандартного кода
        need_online = (not offline_ok) or (phone[1] == "9" and match and match.operator in ("", "-"))
        if need_online:
            data = await query_voxlink(self.http, self.s.voxlink_base, phone, self.s.voxlink_timeout)
            if data:
                html_lines.append(stage1.voxlink_line(data))
                facts.append(
                    f"По данным Voxlink: оператор {data.get('operator')}, "
                    f"регион {', '.join(map(str, data.get('region_gar') or [])) or '—'}"
                )
            elif not offline_ok:
                html_lines.append("Онлайн-перепроверка недоступна — только офлайн-база.")
        hint = stage1.category_hint(phone)
        if hint and not offline_ok:
            html_lines.append(f"💡 Подсказка: префикс {phone[1:4]} обычно — {hint}.")
            facts.append(f"Типовая география префикса {phone[1:4]}: {hint}")
        return facts, "\n".join(html_lines)

    # ---------- обработчики ----------
    def _register(self):
        self.dp.message(CommandStart())(self.on_start)
        self.dp.message(Command("help"))(self.on_start)
        self.dp.message(Command("check", "nomer", "номер", prefix="/#"))(self.on_number_cmd)
        self.dp.message(Command("share", "podelis", "поделюсь", prefix="/#"))(self.on_share)
        self.dp.message(Command("mine", "moyspam", "мойспам", prefix="/#"))(self.on_myspam)
        self.dp.message(Command("del", "udalit", "удалить", prefix="/#"))(self.on_delete)
        self.dp.message(F.voice | F.audio | F.video_note | F.video)(self.on_media)
        self.dp.message(F.text)(self.on_text)

    async def on_start(self, message: Message):
        await message.answer(stage1.START_TEXT)

    async def on_number_cmd(self, message: Message):
        if self._limited(message):
            await message.answer("🛑 Слишком часто, подождите минуту.")
            return
        raw = message.text or ""
        arg = re.sub(r"^[#/]\S+\s*", "", raw).strip()
        phone, _ = stage1.normalize_phone(arg or raw)
        if not phone:
            await message.answer("Пришлите номер, например: /номер +7 977 535-75-77")
            return
        facts, block = await self._facts(phone)
        stats = self.db.stats_for_phone(phone)
        block += "\n" + stage1.labels_line(stats)
        await message.answer(f"📋 <b>Факты (без ИИ-вердикта)</b>\n\n{block}\n\n{stage1.DISCLAIMER}")

    async def on_share(self, message: Message):
        if self._limited(message):
            await message.answer("🛑 Слишком часто, подождите минуту.")
            return
        arg = re.sub(r"^[#/]\S+\s*", "", message.text or "").strip()
        phone, rest = stage1.normalize_phone(arg)
        if not phone:
            await message.answer(
                "Формат: /поделюсь 89775357577 мошенничество «требовали код из СМС»\n"
                "Категории: " + ", ".join(dbmod.CATEGORIES)
            )
            return
        rest = rest.strip()
        category, note = _split_category(rest)
        if not category:
            await message.answer(
                "Не распознал категорию. Выберите одну из: " + ", ".join(dbmod.CATEGORIES)
            )
            return
        note_id = self.db.add_note(phone, category, message.from_user.id, note[:200])
        await message.answer(
            f"✅ Метка #{note_id} добавлена: <b>{escape_safe(category)}</b> для "
            f"{stage1.pretty_phone(phone)}. Спасибо!"
        )

    async def on_myspam(self, message: Message):
        rows = self.db.notes_by_user(message.from_user.id)
        if not rows:
            await message.answer("У вас пока нет меток. Добавьте командой /поделюсь <номер> <категория>.")
            return
        lines = [
            f"<code>{r[0]}</code> · {stage1.pretty_phone(r[1])} · <b>{stage1.escape(r[2])}</b>"
            + (f" · {stage1.escape(r[4])}" if r[4] else "")
            for r in rows
        ]
        await message.answer("<b>Ваши метки</b> (удалить: /удалить <id>):\n" + "\n".join(lines))

    async def on_delete(self, message: Message):
        arg = re.sub(r"^[#/]\S+\s*", "", message.text or "").strip()
        m = re.search(r"\d+", arg)
        if not m:
            await message.answer("Формат: /удалить 12 (id из /мойспам)")
            return
        n = self.db.delete_note(int(m.group()), message.from_user.id, self.s.admin_id)
        await message.answer("🗑 Удалено." if n else "Метка не найдена (или её добавил не вы).")

    async def on_text(self, message: Message):
        if self._limited(message):
            await message.answer("🛑 Слишком часто, подождите минуту.")
            return
        phone, rest = stage1.normalize_phone(message.text or "")
        if not phone:
            await message.answer(
                "Не увидел номер телефона. Пришлите номер (например +7 977 535-75-77) "
                "или голосовое с записью звонка.\n\n/start — справка."
            )
            return
        progress = await message.answer("⏳ Проверяю номер…")
        facts, block = await self._facts(phone)
        stats = self.db.stats_for_phone(phone)
        block += "\n" + stage1.labels_line(stats)
        verdict = await verdictmod.ask_verdict(
            self.http, self.s.llm_url, self.s.llm_model, self.s.llm_api_key,
            stage1.build_llm_input(phone, facts, stats, None, rest or None),
            self.s.llm_timeout,
        )
        text = f"📞 <b>Проверка звонка</b>\n\n{block}"
        if verdict:
            text += f"\n\n🤖 <b>Что это может быть</b>\n{stage1.md_safe(verdict)}"
        else:
            text += "\n\n🤖 ИИ-вердикт временно недоступен — вот голые факты выше."
        text += f"\n\n{stage1.DISCLAIMER}"
        await progress.edit_text(text)

    async def on_media(self, message: Message):
        if self._limited(message):
            await message.answer("🛑 Слишком часто, подождите минуту.")
            return
        media = message.voice or message.audio or message.video_note or message.video
        if media is None:
            return
        size = int(getattr(media, "file_size", 0) or 0)
        if size > 20 * 1024 * 1024:
            await message.answer("Файл больше 20 МБ — бот не сможет его скачать.")
            return
        ok, used, limit = self.db.bump_transcribe(message.from_user.id, self.s.free_transcriptions_per_month)
        if not ok:
            await message.answer(
                f"🔒 Лимит бесплатных расшифровок ({limit}/месяц) исчерпан до конца месяца. "
                "Тарифы появятся позже. Текст звонка можно прислать обычным сообщением с номером."
            )
            return
        progress = await message.answer(
            "🎤 Расшифровываю…"
            + ("" if self.transcriber.ready else " (первый запуск — загружаю модель Whisper, до минуты)")
        )
        suffix = ".oga"
        if message.audio is not None:
            suffix = ".mp3"
        elif message.video_note is not None or message.video is not None:
            suffix = ".mp4"
        path = self.s.tmp_dir / f"voice-{uuid.uuid4().hex}{suffix}"
        try:
            await self.bot.download(media, destination=path)
            text = await self.transcriber.transcribe(path)
        except TranscriptionError as exc:
            self.db.refund_transcribe(message.from_user.id)
            LOGGER.error("Транскрипция: %s", exc)
            await progress.edit_text(f"❌ Не удалось расшифровать: {stage1.escape(str(exc))[:500]}")
            return
        except Exception as exc:  # noqa: BLE001
            self.db.refund_transcribe(message.from_user.id)
            LOGGER.exception("Скачивание/обработка медиа")
            await progress.edit_text(f"❌ Ошибка обработки: {stage1.escape(str(exc))[:300]}")
            return
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        transcript = (text or "").strip()
        if not transcript:
            self.db.refund_transcribe(message.from_user.id)
            await progress.edit_text(
                "🎤 Речь неразборчива (тишина или сильный шум). Попробуйте записать ещё раз "
                "ближе к микрофону."
            )
            return
        # ищем номер в стенограмме
        phone, _ = stage1.normalize_phone(transcript)
        facts, block = (await self._facts(phone)) if phone else ([], "")
        stats = self.db.stats_for_phone(phone) if phone else []
        v_text = await verdictmod.ask_verdict(
            self.http, self.s.llm_url, self.s.llm_model, self.s.llm_api_key,
            "Оцени расшифровку звонка «это развод?».\n"
            + (stage1.build_llm_input(phone, facts, stats, transcript, None) if phone
               else "Номер в стенограмме не определён.\nРасшифровка: " + transcript[:1500]),
            self.s.llm_timeout,
        )
        out = f"🎤 <b>Расшифровка</b> ({used}/{limit} в этом месяце):\n<i>{stage1.escape(transcript[:1200])}</i>"
        if phone:
            out += f"\n\n{block}"
        if v_text:
            out += f"\n\n🤖 <b>Это развод?</b>\n{stage1.md_safe(v_text)}"
        else:
            out += "\n\n🤖 ИИ-оценка недоступна — вот расшифровка, сверьтесь с типовыми схемами сами."
        out += f"\n\n{stage1.DISCLAIMER}"
        await progress.edit_text(out)


def escape_safe(text: str) -> str:
    return stage1.escape(text)


def _split_category(rest: str) -> tuple[str | None, str]:
    """Жадно сопоставляет начало строки с категорией (учитывая пробелы в «родственник в беде»)."""
    low = rest.lower()
    for cat in sorted(dbmod.CATEGORIES, key=len, reverse=True):
        if low.startswith(cat):
            note = rest[len(cat):].strip(" -–—«»\"'")
            return cat, note
    # мягкие варианты
    aliases = {
        "полиция": "полиция/следователь",
        "след": "полиция/следователь",
        "мвд": "полиция/следователь",
        "гос": "госуслуги",
        "есиа": "госуслуги",
        "беседа": "родственник в беде",
        "беда": "родственник в беде",
        "доставка": "курьер/доставка",
        "курьер": "курьер/доставка",
        "спам": "реклама/спам",
        "реклама": "реклама/спам",
        "мошен": "мошенничество",
        "развод": "мошенничество",
        "bank": "банк",
    }
    tok = re.split(r"\s+", low)[0] if low else ""
    for pref, cat in aliases.items():
        if tok.startswith(pref):
            note = rest[len(tok):].strip(" -–—")
            return cat, note
    return None, ""


async def main() -> None:
    setup_logging()
    PID_FILE.write_text(str(os.getpid()), encoding="ascii")
    app = App()
    try:
        app.index = await asyncio.to_thread(nnk.load_or_build, app.s.nnk_dir, app.s.nnk_index)
        me = await app.bot.get_me()
        LOGGER.info("Бот: @%s (id %s)", me.username, me.id)
        if app.s.test_mode:
            print(f"TEST OK: getMe @{me.username} id={me.id} через прокси {app.s.proxy}")
            return
        from aiogram.types import BotCommand

        await app.bot.set_my_commands(
            [
                BotCommand(command="start", description="Справка"),
                BotCommand(command="check", description="Быстрые факты по номеру"),
                BotCommand(command="share", description="Добавить метку"),
                BotCommand(command="mine", description="Мои метки"),
                BotCommand(command="del", description="Удалить метку"),
            ]
        )
        await app.dp.start_polling(app.bot, handle_signals=False)
    finally:
        await app.close()
        try:
            PID_FILE.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
