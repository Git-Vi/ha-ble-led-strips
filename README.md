# BLE LED Strips

[![Validate](https://github.com/Git-Vi/ha-ble-led-strips/actions/workflows/validate.yml/badge.svg)](https://github.com/Git-Vi/ha-ble-led-strips/actions/workflows/validate.yml)
[![Tests](https://github.com/Git-Vi/ha-ble-led-strips/actions/workflows/tests.yml/badge.svg)](https://github.com/Git-Vi/ha-ble-led-strips/actions/workflows/tests.yml)

One Home Assistant custom integration for several families of Bluetooth LE LED strip
controllers. A strip is identified by its BLE address; the protocol driver is picked
from the advertisement, so you do not need a separate integration per brand.

## Supported controllers

| Protocol | Controllers | How it is recognised | Driver origin |
|---|---|---|---|
| `mergbw` | MeRGBW / TG201A family: RGB line and strip, letters, ceiling lights, bulbs (device types 1-8) | BLE service UUID `0x3519` | protocol code from [`rexxars/ha-mergbw`](https://github.com/rexxars/ha-mergbw) v1.0.1, patched |
| `elkbledom` | ELK-BLEDOM family: `ELK-*`, `MELK-*`, `LEDBLE*`, `LED-*`, `JACKYLED*`, `XROCKER*`, `DMRRBA*`, `XSL-*` (27 models in the bundled database) | local name starting with a known model name | protocol code, model database and effects from [`dave-code-ruiz/elkbledom`](https://github.com/dave-code-ruiz/elkbledom) 1.6.9, adapted |

New families are added as another driver subpackage, not as another integration.

## What you get

- **Config flow** - Bluetooth auto-discovery with protocol detection, a picker for
  already discovered strips, and a manual path (address + protocol + model for
  ELK-BLEDOM).
- **One `light` entity per strip** - with the colour modes, effects and attributes the
  protocol actually supports.
- **Extra entities for MeRGBW** - a **Scene** `select` with the 109 dynamic scenes of
  the controller (plus *Solid color* to leave scene mode) and a **Scene speed** `number`
  (0-100 %). Scene commands are `0x06` (index) and `0x0F` (speed); picking *Solid color*
  re-sends the current colour, which leaves scene mode.
- **Static multi-colour patterns (MeRGBW)** - a **Segment pattern** `select` that paints
  the strip as 20 fixed segments (roughly 20-25 cm each) with one static colour per
  segment: presets *Rainbow*, *RGB*, *Seven colors* (command `0x04`, multi-frame) or
  custom colours through `ble_led_strips.set_segment_colors`.
- **Microphone mode (MeRGBW)** - a **Music scene** `select` with the six
  microphone-reactive effects of the controller (*Spectrum1*, *Spectrum2*,
  *Spectrum3*, *Flowing*, *Rolling*, *Rhythm*; command `0x07`, plus *Off* to return to
  the static colour) and a **Microphone sensitivity** `number` (60-100, command `0x08`).
- **Extra entities for ELK-BLEDOM** - effect speed, microphone settings and motor
  (gobo) controls, exposed as `number`, `select` and `switch` entities.
- **Services** - `ble_led_strips.set_random_color`, `ble_led_strips.set_rgb_color`,
  `ble_led_strips.set_segment_colors` (MeRGBW static per-segment colours) and
  `ble_led_strips.send_raw` (ELK-BLEDOM raw command bytes, for protocol features
  the integration does not model yet).
- **Options** - per-entry settings: MeRGBW: `restore_off_after_reset`, `restore_scene`;
  ELK-BLEDOM: `reset`, `delay` (disconnect delay), `model` and `effects_class`.
- **Diagnostics** - state of the runtime instance, with the MAC address masked.
- **No cloud, no telemetry** - talk to the strip over the local Bluetooth adapter or a
  Bluetooth proxy (ESPHome, etc.).

## Installation

Requires [Home Assistant Bluetooth](https://www.home-assistant.io/integrations/bluetooth/)
with at least one adapter or Bluetooth proxy in range.

### Marketplace (Home Assistant 2026.11+)

1. **Settings → Marketplace → Add from link**
2. Enter `Git-Vi/ha-ble-led-strips`
3. Install **BLE LED Strips** and restart Home Assistant when asked.

### HACS

1. HACS → **Custom repositories → Add repository**
2. Repository: `https://github.com/Git-Vi/ha-ble-led-strips`, type **Integration**
3. Install **BLE LED Strips** and restart Home Assistant.

### Manual

Copy `custom_components/ble_led_strips` into your `/config/custom_components/` folder
and restart Home Assistant.

## Configuration

- **Discovered automatically**: when a supported strip advertises, HA shows it in
  **Settings → Devices & services → Discovered**. Confirm the card to add it.
- **Add entry**: *Add integration → BLE LED Strips* lists discovered strips; pick
  **Manually enter a Bluetooth address** if the strip is not currently advertising.
  For ELK-BLEDOM choose the controller model (it decides the command set).

After setup open the entry's **Configure** to change options.

### Options

| Protocol | Option | Meaning |
|---|---|---|
| MeRGBW | `restore_off_after_reset` | If the strip reconnects and reports ON while Home Assistant last knew it as OFF (for example after a power glitch rebooted the controller into its power-on default), send OFF immediately. |
| MeRGBW | `restore_scene` | If a scene/segment pattern is selected and Home Assistant last saw the strip ON, re-send it when the strip reconnects after a dropped link (controller reset, e.g. a power glitch): the scene with its speed or the segment colours. Not applied on an ordinary reconnect or after a Home Assistant restart. |
| ELK-BLEDOM | `reset` | Reset colour to white when the strip is turned on (helps with infrared remotes). |
| ELK-BLEDOM | `delay` | Seconds the BLE connection stays open after the last command; `0` keeps it connected. |
| ELK-BLEDOM | `model` | Controller model override. |
| ELK-BLEDOM | `effects_class` | Effect set used for the `effect_list` values. |

### Services

```yaml
service: ble_led_strips.set_rgb_color
target:
  entity_id: light.led_strip
data:
  r: 255
  g: 64
  b: 0
  brightness: 200
```

```yaml
service: ble_led_strips.set_segment_colors   # MeRGBW only
target:
  entity_id: light.led_strip
data:
  colors:
    - "#ff0000"
    - "#ffff00"
    - "#00ff00"
    - "#00ffff"
    - "#0000ff"
    - "#ff00ff"
```

```yaml
service: ble_led_strips.send_raw   # ELK-BLEDOM only
target:
  entity_id: light.led_strip
data:
  commands:
    - "7e 00 04 f0 00 01 ff 00 ef"
  delay_ms: 80
```

## Behaviour notes

- **MeRGBW**: after a BLE disconnect (or an advertisement while disconnected) the
  integration reconnects with a 2.5 s debounce and backoff `2.5/5/10/30/60 s`, then
  sends `SYNC_STATUS` and writes the real power state to Home Assistant. A controller
  that rebooted into ON becomes visible (and with `restore_off_after_reset` is turned
  back off) instead of staying invisible behind a stale `off`.
- **MeRGBW `turn_off` is verified**: writes are not acknowledged, so after sending OFF
  the integration reads `SYNC_STATUS` back (about 1 s later). If the controller still
  reports ON it retries (leaving a running scene first, since a controller in scene
  mode can ignore the power frame) up to 3 attempts; when the strip stays on, the
  service raises an error and Home Assistant keeps showing ON instead of pretending
  the strip is off.
- **MeRGBW errors surface in the UI**: when the strip cannot be reached, `turn_on` and
  `turn_off` raise a translated error instead of silently doing nothing.
- **ELK-BLEDOM**: the vendor protocol has no guaranteed state-read command, so the
  state stays optimistic and is restored across restarts. Models that declare a
  `query` command (for example `MELK-OF10`, `MELK`, `ELK-BTC`) are verified after
  every `turn_off`: the integration sends `7e 00 01 fa ...`, reads the `0x01`
  status answer (byte 3: `0x23` = on, `0x24` = off) and repeats the OFF frame up
  to 3 times while the controller still reports "on". If it never reacts, the
  service raises `power_not_applied` and HA keeps showing ON. Models without a
  query command, and `ELK-BLEDOB` (its brightness traffic also uses command
  `0x01`), keep the optimistic state; when no answer arrives the command is not
  failed. If the controller resets to its power-on default while HA is idle, HA
  still keeps its last known state until the next command.
- Both protocols refresh the `BLEDevice` reference from new advertisements so
  reconnects survive address rotation and advertisement cache expiry.

## Migrating from `mergbw` / `elkbledom` by `rexxars` / `dave-code-ruiz`

1. Delete the old config entries (or uninstall the old integrations) so only one
   integration talks to the strip.
2. Add the strip through **BLE LED Strips** (discovery or manual: address, protocol,
   and model for ELK-BLEDOM).
3. Entity IDs are created from the device name; check automations/dashboards that
   referenced the old entities and point them at the new ones.

## Repository layout

```
custom_components/ble_led_strips/
  __init__.py          entry setup, Bluetooth callback, services
  config_flow.py       discovery, manual setup, options flow
  const.py             shared keys and protocol ids
  diagnostics.py       config entry diagnostics
  light.py             light platform dispatcher
  number.py / select.py / switch.py   ELK-BLEDOM extra entities
  mergbw/              subpackage: const, discovery, protocol, light (MeRGBW driver)
  elkbledom/           subpackage: const, model, elkbledom (driver), light, number, select,
                       switch, models.json, definitions.json
  brand/               icon.png (256) and icon@2x.png (512)
  translations/        en.json, ru.json
tests/                 pytest suite (82 tests)
.github/workflows/     hassfest + HACS validation + pytest
```

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest -q
```

The test suite runs against `pytest-homeassistant-custom-component`.

## Credits and license

MIT - see [LICENSE](LICENSE); third-party attributions are listed in [NOTICE](NOTICE). The MeRGBW protocol driver derives from
[`rexxars/ha-mergbw`](https://github.com/rexxars/ha-mergbw) (MIT, Espen Hovlandsdal);
the ELK-BLEDOM driver, model database and effects definitions derive from
[`dave-code-ruiz/elkbledom`](https://github.com/dave-code-ruiz/elkbledom) (MIT).
Both were adapted into one integration with shared discovery, config and options
flows, plus the fixes and additions listed in [CHANGELOG.md](CHANGELOG.md).
