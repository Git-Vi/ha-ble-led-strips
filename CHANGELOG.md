# Changelog

## 1.4.0 (2027-01-01)

### Added
- ELK-BLEDOM family: power commands are verified. After a turn-off the driver
  asks the controller for its real state (query `7e 00 01 fa ...`), repeats the
  OFF frame when the controller still reports "on" (up to 3 attempts) and raises
  a translated `HomeAssistantError` (`power_not_applied`) instead of showing a
  false "off" when every attempt is ignored. Models without a query command, or
  whose notifications cannot be read (`ELK-BLEDOB`), keep the optimistic state.
- Notifications are now also enabled on MELK/LEDBLE devices; they were skipped
  before, which made the status answer unreadable.

### Fixed
- No duplicate ON after a model handshake: the post-handshake "restore power"
  frame (`restore_power_after_handshake`) is skipped when a power command is
  already queued, so turning a strip off no longer sends ON first.

## 1.3.0 (2026-12-30)

### Added
- MeRGBW microphone (music) mode: command `0x07` selects one of the six
  microphone-reactive effects of the controller (indices 1-6) and command `0x08`
  sets the microphone sensitivity (60-100).
- New `select` entity **Music scene** with *Off* plus *Spectrum1*, *Spectrum2*,
  *Spectrum3*, *Flowing*, *Rolling*, *Rhythm*. *Off* sends the current colour
  (`0x03`), which makes the controller leave music mode.
- New `number` entity **Microphone sensitivity** (60-100, step 1).
- `SYNC_STATUS` now also parses the microphone sensitivity (byte 17) and the
  controller's power schedule (bytes 7-14); both are shown in diagnostics and
  the light exposes `music_scene` / `mic_sensitivity` as state attributes.
- `restore_scene` re-applies a selected music scene after a dropped link, like it
  already does for dynamic scenes and static segment patterns.

## 1.2.2 (2026-12-30)

### Fixed
- MeRGBW: notifications are now matched against the command that is being waited
  for. A late acknowledgment of the previous command (for example the `0x01` ack
  arriving right after `SYNC_STATUS` was sent) is ignored instead of being
  returned as the response to the current command. Previously this could make the
  status verification read stale bytes and report the strip as OFF while it was
  still on.

## 1.2.1 (2026-12-30)

### Fixed
- MeRGBW `turn_off` is now verified against the strip: writes are not acknowledged,
  so the integration reads `SYNC_STATUS` back about 1 s after sending OFF. If the
  controller still reports ON it retries up to 3 times (leaving a running scene via
  `0x03` before the retry, because a controller in scene mode can ignore the power
  frame). When the strip remains on, the service raises `command_failed` and Home
  Assistant keeps reporting ON instead of a false `off`.
- MeRGBW `turn_on` and `turn_off` raise a translated error (`cannot_connect` /
  `command_failed`) when the strip cannot be reached or does not accept the command,
  instead of silently returning.
- `restore_scene` is applied only when the BLE link actually dropped and Home
  Assistant last knew the strip as ON; it is no longer applied on an ordinary
  reconnect or after a Home Assistant restart, and the controller is left untouched
  when Home Assistant remembered OFF.

## 1.2.0 (2026-12-30)

### Added
- MeRGBW static per-segment colours: command `0x04` (`SET_PART_COLOR`) paints the
  strip as 20 fixed segments (roughly 20-25 cm each) with one RGB colour per
  segment. The payload is `0x01` + 20 RGB triples, sent as a multi-frame command
  (chunks of MTU-8 bytes, sequence numbers 1..n-1 and `0xFF` on the last chunk,
  end-around-carry checksum).
- New `select` entity **Segment pattern** with the presets *Rainbow* (hue sweep),
  *RGB* and *Seven colors*, plus *Solid color* to leave segment mode.
- New service `ble_led_strips.set_segment_colors` to paint custom colours
  (`["#ff0000", "#00ff00", ...]` or `[r, g, b]` triples, up to 20); a shorter list
  repeats cyclically across the segments.
- `restore_scene` also re-applies the selected segment pattern after a controller
  reset or a Home Assistant restart; the light reports `segment_pattern` in its
  attributes.

### Changed
- Choosing a scene, a segment pattern or a plain colour leaves the other mode:
  the controller keeps only one of scene / segment colours / solid colour.

## 1.1.0 (2026-12-30)

### Added
- MeRGBW scenes: a `select` entity **Scene** with the 109 dynamic scenes of the TG201A
  controller (labels and indices reconstructed from Bluetooth captures of the MeRGBW
  app) plus *Solid color* to leave scene mode, and a `number` entity **Scene speed**
  (0-100 %). New protocol commands `0x06` (scene index as uint16 big-endian) and
  `0x0F` (speed, inverted scale).
- MeRGBW option `restore_scene`: after a reconnect (e.g. the controller rebooted from
  a power glitch and lost its effect) re-send the selected scene and its speed; also
  re-applies the restored scene after a Home Assistant restart.
- The `light` entity reports the active scene and speed in its state attributes and
  updates the scene entities after colour/power commands.

### Changed
- The MeRGBW light shares its connection with the scene entities: the select and the
  number use the light's reconnect logic, so commands work after the automatic
  reconnect.

## 1.0.1 (2026-12-29)

### Fixed
- Strips could not be set up: `ConfigEntryNotReady` ("Bluetooth device … was not
  found" / "… couldn't find a nearby device") even though the scanner saw the device.
  Version 1.0.0 stored the address lower-cased (`format_mac`), while Home Assistant's
  Bluetooth manager keys devices by the address exactly as the scanner reports it
  (upper case) — `async_ble_device_from_address()` returned `None`, the per-entry
  advertisement callback matcher never fired and ELK-BLEDOM advertisement matching
  missed the device.
- Addresses are now stored and looked up in the canonical upper-case form; config flow
  `VERSION` is 2 and existing version 1 entries are migrated on load (address in
  entry data and `unique_id` upper-cased).

## 1.0.0 (2026-12-24)

Initial public release: one integration, two protocol families.

### Added
- Unified integration `ble_led_strips` ("BLE LED Strips") with one config entry per
  strip and a `protocol` key: `mergbw` or `elkbledom`.
- Single config flow: Bluetooth discovery with protocol detection (MeRGBW service UUID
  `0x3519`, ELK-BLEDOM model name), picker over discovered strips, manual setup by
  address + protocol (+ model for ELK-BLEDOM).
- Options flow: `restore_off_after_reset` for MeRGBW; `reset`, `delay`, `model`,
  `effects_class` for ELK-BLEDOM.
- Services `set_random_color`, `set_rgb_color` (both protocols) and `send_raw`
  (ELK-BLEDOM).
- Diagnostics for a config entry (runtime state, MAC address masked).
- Brand icons, English and Russian translations, hassfest / HACS / pytest workflows.

### Changed relative to the upstreams
- MeRGBW driver (`rexxars/ha-mergbw` v1.0.1):
  - reconnects after a BLE disconnect and after advertisements while disconnected,
    with 2.5 s debounce and `2.5/5/10/30/60 s` backoff, then re-reads `SYNC_STATUS` and
    writes the real hardware state to Home Assistant;
  - restores the last known power state on start-up so a reconnect can detect a
    controller reset;
  - new `restore_off_after_reset` option: a reconnect that reports ON while HA last
    knew OFF sends OFF and reports OFF.
- ELK-BLEDOM driver (`dave-code-ruiz/elkbledom` 1.6.9):
  - refreshes the `BLEDevice` reference on every advertisement;
  - exposes `is_connected`;
  - entity name falls back to the config entry title when no `name` is stored.
- Shared plumbing: one `hass.data` map keyed by the unified domain, a single
  Bluetooth callback per entry, reload on options change, close connection on
  Home Assistant stop.

### Known limitations
- ELK-BLEDOM state is optimistic (the protocol family has no reliable state-read
  command); a controller reset while idle is not noticed until the next command.
- MeRGBW keeps the BLE session open after setup (no idle disconnect / periodic poll
  yet).
