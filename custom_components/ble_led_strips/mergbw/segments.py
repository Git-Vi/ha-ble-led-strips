"""Static per-segment colour patterns for MeRGBW strips.

Besides the animated scenes (CMD 0x06) the TG201A and similar controllers can
paint the strip in up to 20 fixed segments ("sub-LEDs", roughly 20-25 cm of
strip each) with one static colour per segment.  The vendor app sends the
pattern with CMD 0x04: a leading ``0x01`` byte followed by 20 RGB triples,
split over several BLE writes when the payload does not fit into one write.

The controller does not report the active pattern back, so the selected
option lives in Home Assistant (restored across restarts).
"""

from __future__ import annotations

import colorsys

from .const import SEGMENT_COUNT
from .scenes import SOLID_OPTION

RGB_COLORS: list[tuple[int, int, int]] = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
SEVEN_COLORS: list[tuple[int, int, int]] = [
    (255, 0, 0),
    (0, 255, 0),
    (0, 0, 255),
    (255, 255, 0),
    (0, 255, 255),
    (255, 0, 255),
    (255, 255, 255),
]


def _rainbow() -> list[tuple[int, int, int]]:
    """Full hue sweep across the segments."""
    colors = []
    for index in range(SEGMENT_COUNT):
        hue = index / SEGMENT_COUNT
        red, green, blue = colorsys.hsv_to_rgb(hue, 1.0, 1.0)
        colors.append((round(red * 255), round(green * 255), round(blue * 255)))
    return colors


def fill_segment_colors(
    colors: list[tuple[int, int, int]] | tuple[tuple[int, int, int], ...],
) -> list[tuple[int, int, int]]:
    """Repeat a colour list cyclically until every segment has a colour."""
    if not colors:
        raise ValueError("at least one colour is required")
    return [colors[index % len(colors)] for index in range(SEGMENT_COUNT)]


#: Ordered mapping of select option -> the 20 segment colours it paints.
SEGMENT_PRESETS: dict[str, list[tuple[int, int, int]]] = {
    "Rainbow": _rainbow(),
    "RGB": fill_segment_colors(RGB_COLORS),
    "Seven colors": fill_segment_colors(SEVEN_COLORS),
}

#: Every option of the segment-pattern select: solid colour first, then presets.
SEGMENT_OPTIONS: list[str] = [SOLID_OPTION, *SEGMENT_PRESETS]
