# Litter-Robot Local (Home Assistant Custom Integration)

A local-push Home Assistant custom integration that acts as a transparent bidirectional UDP proxy and local controller for Litter-Robot 3 Connect devices. It forwards packets to the upstream server (`dispatch.prod.iothings.site`), exposes parsed device telemetry natively in Home Assistant, and injects CRC-signed local control commands directly over UDP.

> [!CAUTION]
> 100% unreviewed AI slop

## How It Works

1. Your local DNS server redirects `dispatch.prod.iothings.site` to your Home Assistant host's IP.
2. This integration binds two UDP sockets inside Home Assistant:
   - **Server port** (default `2001`): receives datagrams from the Litter-Robot and relays upstream replies or locally-injected signed commands back to the robot.
   - **Robot port** (default `2000`): forwards datagrams to upstream `dispatch.prod.iothings.site:2001` and receives replies.
3. To avoid a DNS loop caused by the local DNS override, the integration resolves `dispatch.prod.iothings.site` directly against an external DNS server (default `8.8.8.8`) using a built-in async UDP DNS resolver with TTL caching and stale-IP fallback.
4. Parsed telemetry updates Home Assistant entities immediately on each packet. Raw bytes are forwarded unchanged unless sequence-number rewriting is needed.
5. **Local command injection & sequence synchronization:**
   - Commands are signed with the LR3 dual CRC-16/IBM checksum (`seed = 0x10E3`) and monotonically incrementing 16-bit sequence numbers (`msg_num`), persisted across Home Assistant restarts.
   - `AOK`/`NOK` replies to locally-injected commands are consumed locally and not forwarded upstream.
   - If the upstream Whisker server later sends a command with a sequence number behind what was already sent locally, the proxy transparently bumps the sequence number and re-signs the frame, then maps the robot's `AOK`/`NOK` back to upstream's original sequence number.
   - When **Forward traffic to upstream** is disabled (cloud-free mode), the proxy acknowledges robot status packets locally with `AOK,<device_id>`.

## Installation

[![Open your Home Assistant instance and open a repository inside the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=ikonst&repository=lr3-local&category=integration)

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
| Forward traffic to upstream | `true` | Toggle upstream forwarding on/off (cloud-free mode sends local `AOK`s) |
| Upstream server hostname/IP | `dispatch.prod.iothings.site` | Upstream server address |
| Upstream server UDP port | `2001` | Upstream server UDP port |
| External DNS server | `8.8.8.8` | DNS server queried directly for upstream hostname resolution |
| Offline timeout (seconds) | `900` | Marks entities unavailable if no packet arrives within this window (`0` disables) |

All runtime options (robot IP, forwarding toggle, upstream host/port, DNS server, offline timeout) can be updated later via **Configure** on the integration card.

## Entities

Devices are discovered automatically by `device_id` on the first packet received (and restored from the Device Registry on restart).

### Controls
- **Button — Start cleaning cycle** (`<C`)
- **Switch — Power** (`<P1` / `<P0`, soft power on/off)
- **Switch — Nightlight** (`<N1` / `<N0`)
- **Switch — Panel lock** (`<L1` / `<L0`)
- **Switch — Sleep mode** (`<S1` / `<S0`)
- **Select — Clean cycle wait time** (`3 minutes` → `<W3`, `7 minutes` → `<W7`, `15 minutes` → `<WF`)

### Sensors
- **Status** (`enum`): Human-readable state (`Ready`, `Cycle in process`, `Cycle complete`, `Drawer full - warning 1/2/stopped`, `Bonnet removed`, `Cat sensor triggered/interrupted/fault`, `Paused`, `Off`, `Unknown`) with `status_code`, `description`, and `last_msg_num` attributes.
- **Status code** *(diagnostic)*: Raw protocol code (`Rdy`, `CCC`, `DF1`, etc.).
- **Power source**: Raw power field (`AC` / `DC`).
- **Sleep time**: Remaining/configured sleep window when sleep mode is active.
- **Last server command** *(diagnostic)*: Human-readable description of the most recent command sent to the robot, with `command_code` and `last_server_msg_num` attributes.
- **Last seen** *(diagnostic, timestamp)*: UTC timestamp of the last packet received from the robot.
- **CS code** *(diagnostic, disabled by default)*: Raw `CSxxxx` field.

### Binary Sensors
- **Error** (`problem`): `on` for fault/error status codes (or unknown status codes).
- **Drawer full** (`problem`): `on` for `DF1`, `DF2`, `DFS`, `SDF`.
- **Bonnet removed** (`problem`): `on` for `BR`.
- **AC power** (`plug`): `on` when power is `AC`.

## Services

- **`litter_robot_local.set_sleep_mode`**: Turn sleep mode on/off with an optional `start_time` (`HH:MM:SS`, e.g. `19:45:02` sends `<S119:45:02`).
- **`litter_robot_local.send_command`**: Inject any raw command code (e.g. `C`, `W7`, `S119:45:02`) with an optional `msg_num` (`0`–`65535`) override to manually resync the sequence counter if needed.

> **First-time sequence sync tip:** If your Litter-Robot has already been running and rejects your very first local command with `NOK` (because its internal server sequence counter is already higher than `0001`), either trigger one command from the Whisker app (the proxy automatically learns the current counter) or call `litter_robot_local.send_command` once with a higher `msg_num`. Once synced, the counter is persisted across Home Assistant restarts.

## Running Tests

```bash
pytest
```
