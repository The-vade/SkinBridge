from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from aiogram.types.input_file import BufferedInputFile

from bot.skinbridge.validation import SkinValidationError, validate_nickname, validate_skin_png

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("skinbridge.bot")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
API_URL = os.getenv("SKINBRIDGE_API_URL", "http://127.0.0.1:8765").rstrip("/")
API_TOKEN = os.getenv("SKINBRIDGE_API_TOKEN", "").strip()
MINESKIN_API_KEY = os.getenv("MINESKIN_API_KEY", "").strip()
DATABASE_PATH = os.getenv("DATABASE_PATH", "skinbridge.sqlite3")
CHANGE_COOLDOWN_SECONDS = 30
MINESKIN_URL = "https://api.mineskin.org"


class UserStore:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                minecraft_name TEXT NOT NULL,
                nickname_key TEXT NOT NULL UNIQUE,
                last_skin_at INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        self.db.commit()

    def get(self, telegram_id: int) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()

    def owner_of(self, nickname: str) -> int | None:
        row = self.db.execute(
            "SELECT telegram_id FROM users WHERE nickname_key = ?",
            (nickname.casefold(),),
        ).fetchone()
        return int(row["telegram_id"]) if row else None

    def bind(self, telegram_id: int, nickname: str) -> str | None:
        current = self.get(telegram_id)
        owner = self.owner_of(nickname)
        if owner is not None and owner != telegram_id:
            raise ValueError("Этот ник уже занят другим Telegram-пользователем.")

        old_name = current["minecraft_name"] if current else None
        self.db.execute(
            """
            INSERT INTO users(telegram_id, minecraft_name, nickname_key)
            VALUES(?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                minecraft_name = excluded.minecraft_name,
                nickname_key = excluded.nickname_key
            """,
            (telegram_id, nickname, nickname.casefold()),
        )
        self.db.commit()
        return old_name

    def cooldown_left(self, telegram_id: int) -> int:
        row = self.get(telegram_id)
        if not row:
            return 0
        return max(0, CHANGE_COOLDOWN_SECONDS - (int(time.time()) - int(row["last_skin_at"])))

    def mark_skin_changed(self, telegram_id: int) -> None:
        self.db.execute(
            "UPDATE users SET last_skin_at = ? WHERE telegram_id = ?",
            (int(time.time()), telegram_id),
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()


def menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Мой профиль"), KeyboardButton(text="Как загрузить")],
            [KeyboardButton(text="Сбросить скин")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Отправь PNG или выбери действие",
    )


def api_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {API_TOKEN}"}


async def server_request(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            f"{API_URL}{path}",
            json=payload,
            headers=api_headers(),
        ) as response:
            body = await response.text()
            if response.status not in (200, 202):
                raise RuntimeError(f"Сервер ответил HTTP {response.status}: {body[:300]}")
            try:
                return await response.json(content_type=None)
            except Exception:
                return {"status": "accepted"}


def find_texture(data: Any) -> tuple[str, str] | None:
    if isinstance(data, dict):
        texture = data.get("texture")
        if isinstance(texture, dict):
            candidate = texture.get("data", texture)
            if isinstance(candidate, dict):
                value = candidate.get("value")
                signature = candidate.get("signature")
                if isinstance(value, str) and isinstance(signature, str):
                    return value, signature
        for child in data.values():
            found = find_texture(child)
            if found:
                return found
    elif isinstance(data, list):
        for child in data:
            found = find_texture(child)
            if found:
                return found
    return None


def find_job_id(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    job = data.get("job")
    if isinstance(job, dict) and isinstance(job.get("id"), (str, int)):
        return str(job["id"])
    if isinstance(data.get("jobId"), (str, int)):
        return str(data["jobId"])
    return None


async def mineskin_generate(png: bytes) -> tuple[str, str]:
    form = aiohttp.FormData()
    form.add_field("file", png, filename="skin.png", content_type="image/png")
    form.add_field("variant", "unknown")
    form.add_field("visibility", "unlisted")

    headers = {
        "User-Agent": "SkinBridge/0.1.0 (https://github.com/The-vade/SkinBridge)",
        "MineSkin-User-Agent": "SkinBridge/0.1.0",
    }
    if MINESKIN_API_KEY:
        headers["Authorization"] = f"Bearer {MINESKIN_API_KEY}"

    timeout = aiohttp.ClientTimeout(total=25)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(f"{MINESKIN_URL}/v2/queue", data=form, headers=headers) as response:
            payload = await response.json(content_type=None)
            if response.status not in (200, 202):
                raise RuntimeError(f"MineSkin HTTP {response.status}: {str(payload)[:400]}")

        texture = find_texture(payload)
        if texture:
            return texture

        job_id = find_job_id(payload)
        if not job_id:
            raise RuntimeError(f"MineSkin не вернул текстуру или ID задания: {str(payload)[:400]}")

        for _ in range(45):
            await asyncio.sleep(2)
            async with session.get(
                f"{MINESKIN_URL}/v2/queue/{job_id}",
                headers=headers,
            ) as response:
                result = await response.json(content_type=None)
                if response.status not in (200, 202):
                    raise RuntimeError(f"MineSkin status HTTP {response.status}: {str(result)[:300]}")
                texture = find_texture(result)
                if texture:
                    return texture
                status = str(result.get("status", "")).lower() if isinstance(result, dict) else ""
                if status in {"failed", "error"}:
                    raise RuntimeError("MineSkin не смог обработать этот скин.")

    raise RuntimeError("MineSkin слишком долго обрабатывает скин. Попробуй позже.")


async def apply_skin(nickname: str, png: bytes) -> None:
    value, signature = await mineskin_generate(png)
    await server_request(
        "/v1/skins/apply",
        {"nickname": nickname, "value": value, "signature": signature},
    )


async def reset_skin(nickname: str) -> None:
    await server_request("/v1/skins/reset", {"nickname": nickname})


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN.")
    if not API_TOKEN:
        raise RuntimeError("Не задан SKINBRIDGE_API_TOKEN.")
    store = UserStore(DATABASE_PATH)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()

    @dp.message(CommandStart())
    async def start(message: Message) -> None:
        user = store.get(message.from_user.id)
        if user:
            await message.answer(
                f"SkinBridge готов. Твой Minecraft-ник: <b>{user['minecraft_name']}</b>.\n"
                "Отправь PNG-файл как документ, чтобы сменить скин.",
                reply_markup=menu(),
            )
        else:
            await message.answer(
                "Привет! Сначала укажи ник командой <code>/nick Steve</code>.\n"
                "Подтверждения в Minecraft нет: ник закрепляется за первым Telegram-пользователем.",
                reply_markup=menu(),
            )

    @dp.message(Command("nick"))
    async def set_nickname(message: Message, command: CommandObject) -> None:
        if not command.args:
            await message.answer("Использование: <code>/nick Steve</code>")
            return
        try:
            nickname = validate_nickname(command.args)
            current = store.get(message.from_user.id)
            old_name = current["minecraft_name"] if current else None
            owner = store.owner_of(nickname)
            if owner is not None and owner != message.from_user.id:
                raise ValueError("Этот ник уже занят другим Telegram-пользователем.")
            if old_name and old_name.casefold() != nickname.casefold():
                await reset_skin(old_name)
            store.bind(message.from_user.id, nickname)
            await message.answer(f"Теперь твой ник: <b>{nickname}</b>.", reply_markup=menu())
        except (SkinValidationError, ValueError) as exc:
            await message.answer(str(exc))
        except Exception:
            log.exception("Could not update nickname")
            await message.answer("Не удалось связаться с сервером. Ник не изменён.")

    @dp.message(Command("profile"))
    @dp.message(F.text == "Мой профиль")
    async def profile(message: Message) -> None:
        user = store.get(message.from_user.id)
        if not user:
            await message.answer("Сначала укажи ник: <code>/nick Steve</code>.")
            return
        await message.answer(
            f"Твой Minecraft-ник: <b>{user['minecraft_name']}</b>\n"
            f"Telegram ID: <code>{message.from_user.id}</code>",
            reply_markup=menu(),
        )

    @dp.message(Command("reset"))
    @dp.message(F.text == "Сбросить скин")
    async def reset(message: Message) -> None:
        user = store.get(message.from_user.id)
        if not user:
            await message.answer("Сначала укажи ник: <code>/nick Steve</code>.")
            return
        try:
            await reset_skin(user["minecraft_name"])
            await message.answer("Запрос на сброс скина отправлен.", reply_markup=menu())
        except Exception:
            log.exception("Skin reset failed")
            await message.answer("Не удалось связаться с сервером. Попробуй позже.")

    @dp.message(Command("help"))
    @dp.message(F.text == "Как загрузить")
    async def help_message(message: Message) -> None:
        await message.answer(
            "1. Зарегистрируй ник через <code>/nick Steve</code>.\n"
            "2. Отправь скин PNG как <b>файл/документ</b>, не как фото.\n"
            "3. Размер должен быть 64×64, максимум 1 МиБ.\n"
            "Команды: /profile, /nick, /reset."
        )

    @dp.message(F.document)
    async def upload_document(message: Message) -> None:
        user = store.get(message.from_user.id)
        if not user:
            await message.answer("Сначала укажи ник: <code>/nick Steve</code>.")
            return

        document = message.document
        if not document.file_name or not document.file_name.lower().endswith(".png"):
            await message.answer("Нужен PNG-файл. Отправляй его как документ.")
            return
        if document.file_size and document.file_size > 1024 * 1024:
            await message.answer("Файл больше 1 МиБ.")
            return

        wait = store.cooldown_left(message.from_user.id)
        if wait:
            await message.answer(f"Подожди ещё {wait} сек. перед следующей сменой скина.")
            return

        status = await message.answer("Проверяю PNG и отправляю скин на обработку…")
        try:
            file = await bot.get_file(document.file_id)
            downloaded = await bot.download_file(file.file_path)
            png = downloaded.read()
            validate_skin_png(png)
            await apply_skin(user["minecraft_name"], png)
            store.mark_skin_changed(message.from_user.id)
            await status.edit_text(
                f"Скин для <b>{user['minecraft_name']}</b> установлен. "
                "Если игрок сейчас онлайн, обновление придёт без перезахода."
            )
        except SkinValidationError as exc:
            await status.edit_text(str(exc))
        except Exception as exc:
            log.exception("Skin upload failed")
            await status.edit_text(f"Не удалось установить скин: {str(exc)[:250]}")

    @dp.message(F.photo)
    async def reject_compressed_photo(message: Message) -> None:
        await message.answer("Отправь PNG через скрепку как <b>Файл/Документ</b>, иначе Telegram может сжать изображение.")

    @dp.message()
    async def fallback(message: Message) -> None:
        await message.answer("Используй /help или кнопки меню.", reply_markup=menu())

    try:
        log.info("SkinBridge Telegram bot started")
        await dp.start_polling(bot)
    finally:
        store.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
