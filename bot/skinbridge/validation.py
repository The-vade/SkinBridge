from __future__ import annotations

import io
import re

from PIL import Image, UnidentifiedImageError

NICKNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,16}$")
MAX_SKIN_BYTES = 1024 * 1024
SKIN_SIZE = (64, 64)


class SkinValidationError(ValueError):
    pass


def validate_nickname(value: str) -> str:
    nickname = value.strip()
    if not NICKNAME_RE.fullmatch(nickname):
        raise SkinValidationError(
            "Ник должен содержать от 1 до 16 символов: латинские буквы, цифры или _."
        )
    return nickname


def validate_skin_png(data: bytes) -> None:
    if not data:
        raise SkinValidationError("Файл пустой.")
    if len(data) > MAX_SKIN_BYTES:
        raise SkinValidationError("Максимальный размер скина — 1 МиБ.")

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG":
                raise SkinValidationError("Нужен именно PNG-файл. Отправь его как документ, не как фотографию.")
            if image.size != SKIN_SIZE:
                raise SkinValidationError("Размер скина должен быть ровно 64×64 пикселя.")
            image.verify()
    except SkinValidationError:
        raise
    except (UnidentifiedImageError, OSError) as exc:
        raise SkinValidationError("Файл повреждён или не является PNG.") from exc
