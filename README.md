# usv-udp-router

Servicio **FastAPI** de calidad de producción para un **BlueBoat** (USV) que reconfigura en caliente, por API, la IP de destino de todos los flujos UDP críticos —MAVLink, vídeo, Xsens IMU/NMEA, sonar StarFish, Ping— sin editar a mano unidades systemd ni la configuración de BlueOS. Pensado para cambiar la estación de control en marcha de forma atómica y segura.

Ver `docs/PROJECT_OVERVIEW.md` para el contexto completo.

## Endpoints

- `GET /target-ip` → IP actual + `updated_at`.
- `POST /target-ip` → fija nueva IP (`{"target_ip":"...", "force":false}`). Idempotente.
- `POST /apply` → reaplica con la IP persistida (útil tras reboot).
- `GET /status` → IP, `updated_at` y estado por servicio (incluye `systemd_active` y `current_target_ip`).
- `GET /video/stream` → variant activa (`main` | `sub`) y opciones disponibles.
- `POST /video/stream` → cambia variant (`{"variant":"main"|"sub","force":false}`). Reescribe `STREAM_VARIANT` en `video.env` y reinicia el servicio. Idempotente. Ortogonal a `target_ip`.

Validación: solo IPv4. Rechaza CIDR, IP:puerto y hostnames.

Auth opcional vía Bearer token en header `Authorization`, controlada por `USV_UDP_ROUTER_TOKEN`. Sin variable, sin auth.

## Arquitectura

```
usv_udp_router/
  app.py               # FastAPI, endpoints, auth opcional
  config.py            # carga/guardado atómico de config.json
  models.py            # modelos pydantic + validación IPv4
  locks.py             # asyncio.Lock global de apply
  logging_config.py    # masking de credenciales (CAM_URL, RTSP)
  adapters/
    base.py
    systemd_env.py     # genérico para xsens / starfish / video
    blueos_mavlink.py  # endpoint propio en ArduPilot Manager
  services/
    apply_manager.py   # orquesta adapters + política de persistencia
    systemctl.py       # wrapper subprocess con timeout
    atomic_io.py       # tmp + fsync + os.replace + backup
systemd/               # units listas para desplegar + plantillas .env
                       #   rtsp2rtp-local.service       (ffmpeg)
                       #   rtsp2rtp-sdp-http.service    (HTTP del SDP, BindsTo+PartOf)
scripts/
  install.sh           # instalador (correr como root)
  rtsp2rtp_ffmpeg.sh   # wrapper ffmpeg-only invocado por rtsp2rtp-local.service
tests/
```

### Política de fallo

Servicios críticos: `mavlink`, `video`, `xsens`, `starfish`. Si alguno habilitado falla durante un `POST /target-ip`, la respuesta es `500` con detalle por servicio y la IP **no se persiste**. Los `.env` ya escritos quedan respaldados en `/etc/usv-udp-router/backups/`.

### Adaptador BlueOS MAVLink

- Identifica su propio endpoint por `(name="USV UDP Surface", owner="usv-udp-router")`.
- Si la IP cambia → `DELETE` + `POST` (no usa update; BlueOS no lo soporta de forma fiable).
- Nunca toca endpoints `protected=true` ni con otro `owner`.
- `USV_UDP_ROUTER_BLUEOS_DRY_RUN=1` para validar las llamadas sin escribir en BlueOS.

## Instalación (BlueBoat / Raspberry Pi BlueOS host)

El servicio corre como un **usuario de sistema dedicado** (`usv-udp-router`, sin shell, sin home) con `sudo` NOPASSWD limitado a `restart` e `is-active` sobre las cuatro units gestionadas. Desplegar:

```bash
sudo bash scripts/install.sh
```

Esto:

1. Crea el usuario `usv-udp-router` (idempotente).
2. Crea `/opt/usv-udp-router` (código, venv; `0755 usv-udp-router:usv-udp-router`), `/etc/usv-udp-router` (`0750 usv-udp-router:pi`), `/etc/usv-udp-router/backups` (`0700 usv-udp-router`), `/var/lib/usv-udp-router/sdp` (`0755 pi:pi`).
3. Siembra `/etc/usv-udp-router/{xsens,starfish,video}.env` desde plantillas (`0640 usv-udp-router:pi`). El owner escribe (la API), el grupo lee (las units consumidoras corren como `pi`).
4. Instala `/etc/sudoers.d/usv-udp-router` (`0440 root:root`) y lo valida con `visudo -cf`.
5. Hace backup `.bak.<ts>` de las units `xsens-nmea.service`, `StarFish.service`, `rtsp2rtp-local.service` existentes y las sustituye por las migradas a `EnvironmentFile`. Instala además `rtsp2rtp-sdp-http.service`.
6. `daemon-reload`, enable + start de la API (con `USV_UDP_ROUTER_USE_SUDO=1`) y restart de los servicios afectados.

API por defecto en `http://127.0.0.1:8088`. Para verificar el sudo limitado del usuario:

```bash
sudo -u usv-udp-router sudo -ln
```

## Configuración

`/etc/usv-udp-router/config.json` se crea automáticamente con los valores por defecto en el primer arranque. Puede editarse para ajustar puertos, deshabilitar servicios, o cambiar `base_url` de BlueOS.

Variables de entorno reconocidas por la API:

| Variable | Default | Uso |
|---|---|---|
| `USV_UDP_ROUTER_CONFIG` | `/etc/usv-udp-router/config.json` | Ruta del config |
| `USV_UDP_ROUTER_BACKUPS` | `/etc/usv-udp-router/backups` | Dir de backups |
| `USV_UDP_ROUTER_TOKEN` | (ninguno) | Bearer token auth |
| `USV_UDP_ROUTER_BLUEOS_DRY_RUN` | `0` | `1` para no escribir en BlueOS |
| `USV_UDP_ROUTER_USE_SUDO` | `0` | Sin uso si corre como root |
| `USV_UDP_ROUTER_LOG_LEVEL` | `INFO` | Nivel de log |

## Pruebas de aceptación

Lectura inicial:

```bash
curl -s http://127.0.0.1:8088/target-ip | jq .
curl -s http://127.0.0.1:8088/status | jq .
```

Cambio de IP:

```bash
curl -s -X POST http://127.0.0.1:8088/target-ip \
  -H 'Content-Type: application/json' \
  -d '{"target_ip":"10.0.0.50"}' | jq .
```

Validación negativa (debe responder 422):

```bash
curl -s -X POST http://127.0.0.1:8088/target-ip \
  -H 'Content-Type: application/json' \
  -d '{"target_ip":"not-an-ip"}'
```

Verificación de tráfico UDP en el receptor:

```bash
sudo tcpdump -ni any udp port 5600 or udp port 5601 \
  or udp port 1515 or udp port 9999 or udp port 14550
```

En el barco:

```bash
ss -unap
```

## Diagnóstico

```bash
journalctl -u usv-udp-router.service -f
journalctl -u xsens-nmea.service -f
journalctl -u StarFish.service -f
journalctl -u rtsp2rtp-local.service -f
systemctl status usv-udp-router.service
```

Inspección BlueOS para investigar Ping 1D y vídeo gestionado:

```bash
curl -s http://127.0.0.1/helper/v1.0/web_services | jq .
curl -s http://127.0.0.1/ardupilot-manager/v1.0/endpoints | jq .
ss -lunp ; ss -ltnp
ps aux | grep -Ei 'ping|bridge|camera'
```

## Tests

```bash
pip install -e ".[dev]"
pytest -q
```

## Pendientes (fuera de la primera versión)

- Confirmar mecanismo Ping 1D (Bridges en `:27353` o Ping Service) y habilitar adaptador específico.

### Decisiones cerradas (2026-05-01)

- Puerto MAVLink: **`14550`** confirmado.
- Vídeo: **solo script propio** (`rtsp2rtp-local.service`). NO se usa BlueOS Camera Manager.
- `MIRROR_IP` de Xsens: configurable en `xsens.env` (default vacío). NO se gestiona desde la API. Si está vacío, no se envía tráfico espejo.
- Stream `main`/`sub` de la cámara IP: pendiente de implementación (configurable en `.env` y por API).

## Licencia

[MIT](LICENSE) © 2026 mdps

---

> **Aviso:** proyecto experimental que reconfigura flujos de control de un vehículo real; entregado _tal cual_, sin garantía, úsalo bajo tu responsabilidad y no para operación crítica de seguridad.

_Un proyecto de mdps · 2026 · desarrollado en Murcia._
