"""Microphone (music) mode catalogue for MeRGBW controllers.

Controllers with a built-in microphone (TG201A and similar) offer six
microphone-reactive effects, selected with command ``0x07`` carrying a 1-byte
index (1-6).  Command ``0x08`` sets the microphone sensitivity (60-100).

Indices were reconstructed from Bluetooth HCI captures of the MeRGBW app
(project NemoDam/MeRGBW_CLI, music scene ids verified 1:1 against traffic).
The controller does not report the active music scene back, so the selection
lives in Home Assistant.  Speed (``0x0F``) is not used in this mode.
"""

from __future__ import annotations

#: Option that leaves microphone mode (the strip returns to a static colour).
MUSIC_OFF_OPTION = "Off"

#: Ordered mapping of option label -> scene index sent in command 0x07.
MUSIC_SCENES: dict[str, int] = {
    "Spectrum1": 1,
    "Spectrum2": 2,
    "Spectrum3": 3,
    "Flowing": 4,
    "Rolling": 5,
    "Rhythm": 6,
}

#: Scene index -> option label.
MUSIC_SCENE_NAMES: dict[int, str] = {
    index: name for name, index in MUSIC_SCENES.items()
}

#: Every option of the music-scene select: "Off" first, then the scenes.
MUSIC_OPTIONS: list[str] = [MUSIC_OFF_OPTION, *MUSIC_SCENES]
