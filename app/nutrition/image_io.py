"""Safe image decoding for the future AI Nutrition API.

Business A (`/predict-food`) keeps its own decoding in
`app.core.vision_service`; this module is not used there.

Limits follow decision Q122: at most 5 images per request, 8 MB per image.
"""

import io
import warnings
from typing import Optional

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES_PER_REQUEST = 5
MAX_IMAGE_PIXELS = 40_000_000
ALLOWED_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})


class ImageInputError(ValueError):
    """Client-side image problem. `code` is stable and safe to return to clients;
    the message never contains decoder internals."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def validate_batch_size(count: int, max_images: int = MAX_IMAGES_PER_REQUEST) -> None:
    if count < 1:
        raise ImageInputError("no_images", "Cần ít nhất 1 ảnh")
    if count > max_images:
        raise ImageInputError("too_many_images", f"Tối đa {max_images} ảnh mỗi lần")


def load_image(
    data: bytes,
    max_bytes: int = MAX_IMAGE_BYTES,
    max_pixels: int = MAX_IMAGE_PIXELS,
    allowed_formats: Optional[frozenset] = None,
) -> Image.Image:
    """Decode bytes into an upright RGB image or raise `ImageInputError`.

    Steps: size check -> format sniffed from content (not the client MIME) ->
    pixel-count check before decoding -> integrity verify -> full decode ->
    EXIF orientation applied -> RGB.
    """
    allowed = allowed_formats or ALLOWED_FORMATS
    if not data:
        raise ImageInputError("empty", "Tệp ảnh rỗng")
    if len(data) > max_bytes:
        raise ImageInputError("too_large", "Ảnh vượt quá dung lượng cho phép")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            probe = Image.open(io.BytesIO(data))
            fmt = probe.format
            width, height = probe.size
            if fmt not in allowed:
                raise ImageInputError("unsupported_format", "Định dạng ảnh không được hỗ trợ")
            if width <= 0 or height <= 0 or width * height > max_pixels:
                raise ImageInputError("too_many_pixels", "Kích thước ảnh quá lớn")
            probe.verify()

            image = Image.open(io.BytesIO(data))
            image.load()
    except ImageInputError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        ValueError,
    ):
        raise ImageInputError("corrupt", "Không đọc được ảnh") from None

    image = ImageOps.exif_transpose(image)
    if image.mode != "RGB":
        if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            image = background
        else:
            image = image.convert("RGB")
    return image
