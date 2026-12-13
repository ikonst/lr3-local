# Litter-Robot Local (Home Assistant Custom Integration)

A local-push Home Assistant custom integration that acts as a transparent bidirectional UDP proxy for Litter-Robot 3 Connect devices, forwarding packets to the upstream server (`dispatch.prod.iothings.site`) while exposing parsed device telemetry natively in Home Assistant — no MQTT broker or external script required.

## How It Works

1. Your local DNS server redirects `dispatch.prod.iothings.site` to your Home Assistant host's IP.
2. This integration binds two UDP sockets inside Home Assistant:
   - **Server port** (default `2001`): receives datagrams from the Litter-Robot and relays upstream replies back to the robot.
   - **Robot port** (default `2000`): forwards datagrams to upstream `dispatch.prod.iothings.site:2001` and receives replies.
3. To avoid a DNS loop caused by the local DNS override, the integration resolves `dispatch.prod.iothings.site` directly against an external DNS server (default `8.8.8.8`) using a built-in async UDP DNS resolver with TTL caching and stale-IP fallback.
4. Parsed telemetry updates Home Assistant entities immediately on each packet. Raw bytes are always forwarded unchanged, even if a packet format is unrecognized.

> **Note:** Local command injection is intentionally not included because upstream/robot frames require a checksum/CRC that is not generated locally.

## Installation

### Manual
1. Copy `custom_components/litter_robot_local` into your Home Assistant `<config>/custom_components/` directory.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for **Litter-Robot Local**.

### HACS
Add this repository as a custom repository (category: **Integration**) in HACS, install **Litter-Robot Local**, and restart Home Assistant.

## Network Requirements

- **Home Assistant OS / Supervised / Docker (`network_mode: host`)**: UDP ports `2000` and `2001` bind directly on the host.
- **Docker (bridge mode)**: expose `2000/udp` and `2001/udp`.
- Ensure your router/NAT forwards upstream responses to UDP port `2000` (matching your existing setup).

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| Listen IP address | `0.0.0.0` | Local interface to bind UDP sockets on |
| Local server port | `2001` | UDP port pretending to be `dispatch.prod.iothings.site` |
| Local robot port | `2000` | UDP port used as source port to upstream and to receive replies |
| Litter-Robot IP address | *(blank)* | Optional fixed robot IP; auto-detected from incoming packets when left blank |
| Forward traffic to upstream | `true` | Toggle upstream forwarding on/off |
| Upstream server hostname/IP | `dispatch.prod.iothings.site` | Upstream server address |
| Upstream server UDP port | `2001` | Upstream server UDP port |
| External DNS server | `8.8.8.8` | DNS server queried directly for upstream hostname resolution |
| Offline timeout (seconds) | `900` | Marks entities unavailable if no packet arrives within this window (`0` disables) |

All runtime options (robot IP, forwarding toggle, upstream host/port, DNS server, offline timeout) can be updated later via **Configure** on the integration card.

## Entities

Devices are discovered automatically by `device_id` on the first packet received (and restored from the Device Registry on restart).

### Sensors
- **Status** (`enum`): Human-readable state (`Ready`, `Cycle in process`, `Cycle complete`, `Drawer full - warning 1/2/stopped`, `Bonnet removed`, `Cat sensor triggered/interrupted/fault`, `Paused`, `Off`, `Unknown`) with `status_code`, `description`, and `last_msg_num` attributes.
- **Status code** *(diagnostic)*: Raw protocol code (`Rdy`, `CCC`, `DF1`, etc.).
- **Power source**: Raw power field (`AC` / `DC`).
- **Clean cycle wait time** (`duration`, minutes): Parsed from `W3` (3 min), `W7` (7 min), `WF` (15 min).
- **Sleep time**: Remaining/configured sleep window when sleep mode is active.
- **Last server command** *(diagnostic)*: Human-readable description of the most recent command sent by upstream (e.g., `Start cleaning cycle`).
- **Last seen** *(diagnostic, timestamp)*: UTC timestamp of the last packet received from the robot.
- **CS code** *(diagnostic, disabled by default)*: Raw `CSxxxx` field.

### Binary Sensors
- **Nightlight**: `on` for `NL1`, `off` for `NL0`.
- **Panel lock**: `on` for `PL1`, `off` for `PL0`.
- **Sleep mode**: `on` for `SM1`, `off` for `SM0`.
- **Error** (`problem`): `on` for fault/error status codes (or unknown status codes).
- **Drawer full** (`problem`): `on` for `DF1`, `DF2`, `DFS`, `SDF`.
- **Bonnet removed** (`problem`): `on` for `BR`.
- **AC power** (`plug`): `on` when power is `AC`.

## Running Tests

```bash
pytest
```
