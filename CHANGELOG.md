# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y versionado [SemVer](https://semver.org/lang/es/).

## [0.2.0] — 2026-05-04

### Added (post boat-deployment iteration)
- `POST /video/stream` acepta `variant: "off"` para detener el reenvío de vídeo. La unit se para (`systemctl stop`) y `STREAM_VARIANT=off` queda persistido en `video.env`. La unit es defensive en arranque: si arranca con `STREAM_VARIANT=off` (p.ej. tras reboot antes de que la API reaplique), el bash del `ExecStart` sale con `exit 0` sin lanzar ffmpeg.
- `USV_UDP_ROUTER_REAPPLY_ON_STARTUP` (default `1`): al arrancar la API se ejecuta un `apply()` con la `target_ip` persistida. Necesario porque ArduPilot Manager recrea su endpoint nativo `GCS Client Link` (owner=`ardupilot-manager`, udpout `192.168.2.1:14550`) en cada boot — sin re-apply tendríamos tráfico MAVLink duplicado o `EndpointCreationFail`.
- Resolución automática de conflictos en `BlueOSMavlinkEndpointAdapter`: cualquier endpoint no-propio, no-`protected`, `enabled=true` con el mismo `(connection_type, argument)` se desactiva (DELETE+POST con `enabled=false`) si su `place` no coincide con `target_ip`. Si su `place` ya coincide, se respeta y NO creamos uno propio (acción `noop_native_endpoint_routes_target`); si ya teníamos uno propio en ese caso, se elimina (`removed_self_native_endpoint_suffices`). Se ignoran endpoints `protected=true` y los ya `enabled=false`.
- Sudoers: `Cmnd_Alias USV_UDP_ROUTER_STOP` para `systemctl stop` sobre `rtsp2rtp-local.service` y `rtsp2rtp-sdp-http.service`.

### Changed (post boat-deployment iteration)
- Timeout del cliente HTTP del adaptador BlueOS subido a 90s (antes 30s, originalmente 5s). Operaciones de cambio de endpoint disparan reinicio de `mavlink-routerd`, que en el RPi del barco puede tardar varios segundos.
- `Systemctl` wrapper expone `stop()`. `apply_manager.set_video_stream` parará la unit cuando la variant sea `off` y la reiniciará al volver a `main`/`sub`.
- Unit `rtsp2rtp-local.service`: añadida rama `off` en el case del `ExecStart` (sale `exit 0`).

### Bugfixes encontrados durante el primer despliegue real en el barco
- `pyproject.toml`: `requires-python` bajado a `>=3.9` (Raspbian 11 trae Python 3.9.2). Añadida dependencia `eval_type_backport` necesaria para que pydantic resuelva PEP 604 unions (`str | None`) en runtime sobre 3.9.
- `systemd/usv-udp-router.service`: puerto cambiado a `8089` (colisión con `ttyd` en `:8088`), bind a `0.0.0.0` (la API se invoca desde el topside, no localmente). Eliminados los hardenings que **implícitamente fuerzan `NoNewPrivileges=yes`** y rompen el setuid de `sudo`: `RestrictSUIDSGID`, `ProtectKernelTunables`, `LockPersonality` (y por extensión, evitar `ProtectKernelModules`, `ProtectKernelLogs`, `ProtectClock`, `RestrictNamespaces`, `RestrictRealtime`, `RestrictAddressFamilies`, `MemoryDenyWriteExecute`). Síntoma: `sudo: effective uid is not 0, is /usr/bin/sudo on a file system with the 'nosuid' option set` aunque `NoNewPrivileges=false` estuviera explícito.
- `BlueOSMavlinkEndpointAdapter`: `httpx.Client` con `follow_redirects=True`. nginx delante de `ardupilot-manager` 307-redirige `/endpoints` → `/endpoints/` y httpx por defecto no sigue redirects, lo que rompía silenciosamente list/POST/DELETE.

### Added
- `HTTP_PORT` en plantilla `video.env` y propagado al `ExecStart` del script.
- API de stream variant: `GET /video/stream` y `POST /video/stream` con `{"variant":"main"|"sub","force":bool}`. Idempotente; reescribe `STREAM_VARIANT` en `video.env` con escritura atómica + backup y reinicia `rtsp2rtp-local.service`. Devuelve 409 si el servicio `video` no está configurado como `systemd_env`. Ortogonal a `target_ip`.
- `scripts/rtsp2rtp_ffmpeg.sh`: wrapper ffmpeg-only del router (autónomo, sin dependencias de servicios de streaming externos). Enmascara credenciales en stdout (`${url%%@*}@***`).
- `systemd/rtsp2rtp-sdp-http.service`: unit dedicada que sirve **solo** el directorio aislado del SDP (`/var/lib/usv-udp-router/sdp/`). `BindsTo=` + `PartOf=` + `After=` `rtsp2rtp-local.service` para arrastrar restart/stop. Soluciona el problema del `python3 -m http.server` huérfano que dejaba el script original al reiniciar.
- `install.sh`: crea `/var/lib/usv-udp-router/sdp/` (`pi:pi 0755`), instala el wrapper ffmpeg en `/opt/usv-udp-router/scripts/`, instala la nueva unit del SDP HTTP server, fuerza `chown root:pi` y `0640` en `video.env`.
- Plantilla `video.env`: `CAM_URL_MAIN`, `CAM_URL_SUB`, `STREAM_VARIANT=main`. La unit `rtsp2rtp-local.service` resuelve `CAM_URL` a partir de la variant en cada arranque (con fallback a `CAM_URL` plano por compatibilidad).
- Filtro de logging amplía masking a `CAM_URL_MAIN=` y `CAM_URL_SUB=`.
- `BlueOSPingBridgeAdapter` stub deshabilitado por defecto en `adapters/blueos_ping.py`. Documenta los pasos de investigación a ejecutar antes de implementarlo (Bridget en `/bridget/v1.0/` o `:27353`, Ping Service nativo, o script propio).

### Changed
- **La API ya no corre como `root`**: usuario de sistema dedicado `usv-udp-router` (sin shell, sin home) con `sudo` NOPASSWD acotado a `restart`/`is-active` sobre las cuatro units gestionadas. Plumbing (`USV_UDP_ROUTER_USE_SUDO=1`) ya estaba en el código. Nuevo fichero `systemd/usv-udp-router.sudoers` instalado a `/etc/sudoers.d/usv-udp-router` (`0440 root:root`, validado con `visudo -cf`). Hardenings añadidos en la unit (`ProtectSystem=strict`, `ProtectHome=true`, `ReadWritePaths=/etc/usv-udp-router`, `ReadOnlyPaths=/opt/usv-udp-router`, etc.). `NoNewPrivileges=false` por compatibilidad con `sudo`.
- `scripts/install.sh`: crea el usuario `usv-udp-router` de forma idempotente, aplica perms `usv-udp-router:pi 0640` a los `.env` (owner escribe, grupo `pi` lee desde las consumer units), `0700` a `backups/`, `0640` a `config.json`. Instala y valida el sudoers.
- `systemd/rtsp2rtp-local.service`: ahora ejecuta solo ffmpeg vía wrapper en `/opt/usv-udp-router/scripts/rtsp2rtp_ffmpeg.sh` (no lanza ya el HTTP server). Hardenings añadidos (`NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`, `ProtectHome=read-only`, `ProtectKernelTunables`, `ProtectControlGroups`, `RestrictSUIDSGID`, `LockPersonality`, `ReadWritePaths=/var/lib/usv-udp-router/sdp`, `KillMode=control-group`, `TimeoutStopSec=10`).
- `systemd/xsens-nmea.service`: reintroducidos `Requires=`/`After=` del device by-id de Xsens (perdidos respecto a la unit original). Wrapper bash con `--mirror-ip` condicional: solo se añade el flag si `MIRROR_IP` no está vacío.
- `systemd/StarFish.service`: reintroducidos `Requires=` device by-id, `StartLimitBurst=5`, hardenings (`NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=full`, `ProtectKernelTunables`, `ProtectControlGroups`), `LimitNOFILE`, `IOSchedulingClass`, `Nice`, `TimeoutStopSec` y `KillMode` que tenía la unit original.
- `systemd/env-templates/xsens.env`: `MIRROR_IP=` vacío por defecto. NO se gestiona desde la API.
- `systemd/env-templates/video.env`: añadido `HTTP_PORT=8090`.

### Decisions
- Puerto MAVLink confirmado en **`14550`**.
- Vídeo: solo script propio. **NO se usa BlueOS Camera Manager.**
- `MIRROR_IP` Xsens: configurable solo en `.env`, default vacío, fuera del alcance de la API.

## [0.1.0] — 2026-05-01

Primera iteración funcional del servicio `usv-udp-router`.

### Added
- Estructura base del paquete `usv_udp_router/` con configuración persistente, modelos Pydantic y validación estricta IPv4 (rechaza CIDR, `IP:puerto`, hostnames, IPv6).
- Escritura atómica (`tmp + fsync + os.replace`) y backups timestamped en `/etc/usv-udp-router/backups/`.
- `Systemctl` wrapper con timeout, captura de stdout/stderr y soporte opcional `sudo -n`.
- `SystemdEnvAdapter`: parser `.env` que preserva comentarios, líneas en blanco, orden y claves no gestionadas (`CAM_URL`, `MIRROR_IP`, `SERIAL_PORT`...). Idempotente: no reinicia si IP/puerto no cambian.
- `BlueOSMavlinkEndpointAdapter` contra `ardupilot-manager/v1.0/endpoints` con estrategia DELETE+POST, identificación por `(name, owner)`, rechazo explícito de endpoints `protected=true` propios e ignorando endpoints con otro `owner`. Modo `dry_run` para validación inicial.
- `ApplyManager`: orquesta los adaptadores con política "no persistir IP si un servicio crítico habilitado falla" (críticos: `mavlink`, `video`, `xsens`, `starfish`).
- API FastAPI con `GET /target-ip`, `POST /target-ip` (idempotente, `force` opcional), `POST /apply`, `GET /status`. Lock asyncio global para serializar applies.
- Auth opcional por Bearer token vía `USV_UDP_ROUTER_TOKEN`.
- Filtro de logging que enmascara credenciales RTSP (`user:pass@`) y `CAM_URL=...`.
- Unidades systemd migradas a `EnvironmentFile` para `xsens-nmea.service`, `StarFish.service`, `rtsp2rtp-local.service`, más `usv-udp-router.service` corriendo como `root`.
- Plantillas iniciales de `xsens.env`, `starfish.env`, `video.env` y `scripts/install.sh` idempotente que respalda units existentes antes de sustituirlas.
- Documentación: `README.md` operativo y `docs/PROJECT_OVERVIEW.md`.
- Suite de 67 tests con `pytest`, `respx` (BlueOS) y `TestClient` de FastAPI.

### Verified externally
- BlueOS ArduPilot Manager: campos del modelo de endpoint (`name`, `owner`, `connection_type`, `place`, `argument`, `persistent`, `protected`, `enabled`).
- MAVLink Camera Manager en puerto `6020` (referencia para futura integración de vídeo BlueOS).
- Bridget (Serial Bridges BlueOS) en puerto `27353` (referencia para futura integración Ping 1D).

### Pending / open questions
- Confirmar mecanismo real de Ping 1D antes de habilitar su adaptador.
- Decidir bind `0.0.0.0` vs `127.0.0.1` y activación del token de auth.
