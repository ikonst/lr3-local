# Litter-Robot 3 Local

A local Home Assistant integration for Litter-Robot 3 Connect devices. Your Litter-Robot talks directly to Home Assistant for instant status updates and local control — either completely cloud-free, or alongside the Whisker app.

> [!CAUTION]
> 100% unreviewed AI slop

## Installation

[![Open your Home Assistant instance and open a repository inside the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=ikonst&repository=lr3-local&category=integration)

1. Install **Litter-Robot 3 Local** via the Marketplace button above (or copy `custom_components/litter_robot_local` into your `<config>/custom_components/` directory).
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for **Litter-Robot 3 Local**.

## How It Works

### 1. Local DNS Redirect
Configure your home router (or local DNS server, such as Pi-hole or AdGuard Home) to resolve `dispatch.prod.iothings.site` to your Home Assistant's local IP address.

### 2. Choose Your Mode
You choose a mode during setup, and you can switch modes or edit settings at any time from the integration's **3-dot menu → Reconfigure**:

- **Local-only (cloud-free):** Home Assistant talks to your Litter-Robot directly and handles everything on its own — no Whisker cloud or internet access needed. Only UDP port `2001` is required.
- **Proxy (cloud + local control):** Home Assistant forwards traffic to the Whisker cloud so the official mobile app keeps working, while still giving you instant local status updates and allowing Home Assistant to send commands locally. Uses UDP ports `2001` and `2000` (with router forwarding for cloud replies) and queries an external DNS server (default `8.8.8.8`) to avoid looping back to your local DNS redirect.

> **Docker note:** Home Assistant OS, Supervised, and Docker with `network_mode: host` work out of the box. If you run Docker in bridge mode, expose `2001/udp` (and `2000/udp` in Proxy mode).

## Configuration

### Local-only mode
| Option | Default | Description |
| --- | --- | --- |
| Listen IP address | `0.0.0.0` | Local interface to listen on |
| Local UDP port | `2001` | UDP port that receives traffic from the Litter-Robot |
| Litter-Robot IP address | *(blank)* | Optional fixed robot IP (auto-detected if left blank) |
| Offline timeout (seconds) | `900` | Marks the device unavailable if no update arrives within this window (`0` disables) |

### Additional options in Proxy mode
| Option | Default | Description |
| --- | --- | --- |
| Local robot port | `2000` | UDP port used to communicate with the Whisker cloud server |
| Upstream server hostname/IP | `dispatch.prod.iothings.site` | Whisker server address |
| Upstream server UDP port | `2001` | Whisker server UDP port |
| External DNS server | `8.8.8.8` | DNS server queried directly to resolve the upstream hostname |

## Entities

Your Litter-Robot is discovered automatically on the first update it sends (and restored automatically after Home Assistant restarts).

### Controls
- **Start cleaning cycle** (button)
- **Power** (switch — soft power on/off)
- **Nightlight** (switch)
- **Panel lock** (switch)
- **Sleep mode** (switch)
- **Clean cycle wait time** (select — 3, 7, or 15 minutes)

### Sensors
- **Status**: Current state (`Ready`, `Cycle in process`, `Cycle complete`, `Drawer full - warning 1/2/stopped`, `Bonnet removed`, `Cat sensor triggered/interrupted/fault`, `Paused`, `Off`, `Unknown`).
- **Power source**: `AC` or backup battery.
- **Sleep time**: Active sleep window timer when sleep mode is enabled.
- **Status code**, **Last server command**, **Last seen**, and **CS code** *(disabled by default)* under Diagnostics.

### Binary Sensors
- **Error**: On when the unit reports a fault or unknown status.
- **Drawer full**: On when the waste drawer warning or full stop is active.
- **Bonnet removed**: On when the bonnet is removed.
- **AC power**: On when plugged into AC power.

## Services

- **`litter_robot_local.set_sleep_mode`**: Turn sleep mode on or off, with an optional `start_time` (`HH:MM:SS`).
- **`litter_robot_local.send_command`**: Send a raw Litter-Robot 3 command code (for advanced use).

## Running Tests

```bash
pytest
```
