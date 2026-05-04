# Project overview — Dynamic UDP destination control on a BlueBoat / BlueOS USV

Concise, objective overview of the problem, the system context and the design.
Operational reference for the public version of the service.

## 1. Problem

A BlueBoat (Blue Robotics USV running BlueOS on an onboard Raspberry Pi) sends several
**critical UDP streams** to the surface control station:

- MAVLink / vehicle control.
- Video.
- Xsens inertial data as NMEA over UDP.
- Ping 1D sonar.
- StarFish sonar.

After the boat's network was extended (extra devices, Starlink connectivity, additional
routing), the receiving station's IP is no longer fixed. The goal is to **switch the surface
receiver on the fly**, without hand-editing systemd units or BlueOS configuration — in a way
that is controlled, persistent and verifiable.

## 2. System context

BlueOS normally sends control and video over UDP to a surface host on the local boat network
(typically `192.168.2.1`). With the network changes the receiver may be a different address per
operating scenario, so a small **local control layer** updates the UDP destination safely.

## 3. Functional scope

| Stream | Source | Strategy |
|--------|--------|----------|
| MAVLink / control | BlueOS / ArduPilot Manager | Create/replace a non-protected endpoint via the BlueOS internal API |
| Video | Own `rtsp2rtp-local.service` (ffmpeg) | `EnvironmentFile` + systemd restart; `main`/`sub` variant selectable via API |
| Xsens NMEA | Own service | Migrate to `EnvironmentFile` and restart |
| StarFish | Own service | Migrate to `EnvironmentFile` and restart |
| Ping 1D | BlueOS | Pending: confirm Ping Service vs Serial Bridges before enabling an adapter |

**Out of scope:** multi-destination/multicast, graphical UI, network reconfiguration
(Starlink/VPN/routes), automatic discovery of the best surface station.

## 4. API

FastAPI service. Main endpoints:

- `GET /target-ip` — current IP + `updated_at`.
- `POST /target-ip` — set a new IP (`{"target_ip": "...", "force": false}`). Idempotent.
- `POST /apply` — reapply with the persisted IP (e.g. after reboot).
- `GET /status` — IP, `updated_at` and per-service state (`systemd_active`, `current_target_ip`).
- `GET` / `POST /video/stream` — read/select the active camera variant (`main` | `sub` | `off`).

Validation accepts **IPv4 only** (rejects CIDR, `IP:port`, hostnames, IPv6). Optional Bearer-token
auth via `USV_UDP_ROUTER_TOKEN`.

## 5. Configuration

State persists in `/etc/usv-udp-router/config.json` (created with defaults on first run). Writes
are **atomic** (`tmp + fsync + os.replace`) with timestamped backups under `backups/`.

## 6. systemd & security model

The API runs as a **dedicated system user** (`usv-udp-router`, no shell, no home) with `sudo`
NOPASSWD scoped to `restart` / `is-active` on the managed units only. The unit applies
hardening (`ProtectSystem=strict`, `ProtectHome`, restricted `ReadWritePaths`, …) compatible with
the scoped `sudo`. The managed device services consume the same `.env` files via `EnvironmentFile`,
so they keep working standalone.

## 7. BlueOS integrations

- **MAVLink:** the adapter owns a single endpoint identified by `(name, owner)`, never touches
  `protected` endpoints or those owned by others, and replaces its own with DELETE+POST when the
  IP changes (BlueOS doesn't support reliable in-place update). A dry-run mode validates calls
  without writing.
- **Video:** an own ffmpeg pipeline (`rtsp2rtp-local.service`) serves the RTP/SDP locally; BlueOS
  Camera Manager is intentionally not used.
- **Ping 1D:** adapter stubbed/disabled until the real mechanism (Ping Service vs Serial Bridges)
  is confirmed.

## 8. Internal design

- `adapters/` — one adapter per integration kind (`systemd_env` generic for Xsens/StarFish/video,
  `blueos_mavlink` for ArduPilot Manager).
- `services/` — `apply_manager` (orchestration + persistence policy), `systemctl` (subprocess
  wrapper with timeout), `atomic_io` (atomic writes + backups).
- A global asyncio lock serializes `apply` operations.
- **Failure policy:** if any enabled *critical* service (`mavlink`, `video`, `xsens`, `starfish`)
  fails during a `POST /target-ip`, the response is `500` and the IP is **not** persisted.

## 9. Observability & validation

Credentials (RTSP URLs, `CAM_URL`) are masked in logs. Idempotent operations avoid needless
restarts. IPv4 validation is strict. Acceptance is verified end-to-end with `curl`, `tcpdump` on
the managed UDP ports, and the BlueOS introspection endpoints (see the README).

## 10. Closed decisions

- MAVLink port: **`14550`**.
- Video: own script only; BlueOS Camera Manager not used.
- Xsens `MIRROR_IP`: configurable in `.env` (default empty), outside the API scope.
