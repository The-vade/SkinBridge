import io
import unittest

from PIL import Image

from skinbridge.validation import (
    SkinValidationError,
    validate_nickname,
    validate_skin_png,
)


class ValidationTests(unittest.TestCase):
    def test_valid_nickname(self):
        self.assertEqual(validate_nickname("Player_123"), "Player_123")

    def test_invalid_nickname(self):
        for value in ("", "a b", "verylongnickname123", "кириллица", "bad!"):
            with self.subTest(value=value):
                with self.assertRaises(SkinValidationError):
                    validate_nickname(value)

    def test_valid_skin_png(self):
        output = io.BytesIO()
        Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(output, format="PNG")
        validate_skin_png(output.getvalue())

    def test_wrong_skin_dimensions(self):
        output = io.BytesIO()
        Image.new("RGBA", (128, 128)).save(output, format="PNG")
        with self.assertRaises(SkinValidationError):
            validate_skin_png(output.getvalue())

    def test_jpeg_is_rejected(self):
        output = io.BytesIO()
        Image.new("RGB", (64, 64)).save(output, format="JPEG")
        with self.assertRaises(SkinValidationError):
            validate_skin_png(output.getvalue())


if __name__ == "__main__":
    unittest.main()
