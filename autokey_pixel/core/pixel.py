"""Pixel capture under the mouse cursor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..platform import get_backend


@dataclass(frozen=True)
class PixelSample:
    x: int
    y: int
    r: int
    g: int
    b: int
    at: datetime

    @property
    def hex(self) -> str:
        return f"#{self.r:02X}{self.g:02X}{self.b:02X}"

    @property
    def rgb(self) -> str:
        return f"({self.r}, {self.g}, {self.b})"

    def summary(self) -> str:
        return f"{self.hex}  ({self.x}, {self.y})  {self.at:%H:%M:%S}"


def sample_from_image(image, x: int, y: int) -> PixelSample:
    """Amostra de um ponto de uma imagem (QImage) com as coordenadas da própria imagem."""
    if not (0 <= x < image.width() and 0 <= y < image.height()):
        raise OSError(f"O ponto ({x}, {y}) está fora da captura.")
    color = image.pixelColor(x, y)
    return PixelSample(x, y, color.red(), color.green(), color.blue(), datetime.now())


def capture() -> PixelSample:
    """Read the cursor position and the screen color at that point."""
    backend = get_backend()
    x, y = backend.cursor_pos()
    r, g, b = backend.pixel_at(x, y)
    return PixelSample(x, y, r, g, b, datetime.now())
