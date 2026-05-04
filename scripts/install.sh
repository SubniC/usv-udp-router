#!/usr/bin/env bash
# USV UDP Router installer.
# Run as root on the BlueBoat (Raspberry Pi / BlueOS host shell).
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "must run as root" >&2
  exit 1
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="/opt/usv-udp-router"
CONFIG_DIR="/etc/usv-udp-router"
SYSTEMD_DIR="/etc/systemd/system"
SDP_DIR="/var/lib/usv-udp-router/sdp"
APP_USER="usv-udp-router"
APP_GROUP="usv-udp-router"
# Group used by consumer units (xsens-nmea, StarFish, rtsp2rtp-local). The
# .env files are owned by APP_USER and group-readable by this user so the
# units can load them.
CONSUMER_USER="pi"

echo "[1/8] ensuring system user '$APP_USER' exists"
if ! id -u "$APP_USER" >/dev/null 2>&1; then
  useradd --system --no-create-home --shell /usr/sbin/nologin \
    --home-dir /nonexistent "$APP_USER"
  echo "  - created system user $APP_USER"
else
  echo "  - user $APP_USER already exists"
fi

echo "[2/8] creating $INSTALL_DIR, $CONFIG_DIR, $SDP_DIR"
mkdir -p "$INSTALL_DIR" "$CONFIG_DIR" "$CONFIG_DIR/backups" \
  "$INSTALL_DIR/scripts" "$SDP_DIR"
# /etc/usv-udp-router: API writes here; consumer units (User=pi) read .env.
chown "$APP_USER:$CONSUMER_USER" "$CONFIG_DIR"
chmod 0750 "$CONFIG_DIR"
chown "$APP_USER:$APP_GROUP" "$CONFIG_DIR/backups"
chmod 0700 "$CONFIG_DIR/backups"
# SDP dir: written by ffmpeg (User=pi via rtsp2rtp-local), served by HTTP unit.
chown "$CONSUMER_USER:$CONSUMER_USER" "$SDP_DIR" 2>/dev/null || true
chmod 0755 "$SDP_DIR"

echo "[3/8] copying source"
cp -r "$REPO_DIR/usv_udp_router" "$INSTALL_DIR/"
cp "$REPO_DIR/pyproject.toml" "$INSTALL_DIR/"
install -m 0755 "$REPO_DIR/scripts/rtsp2rtp_ffmpeg.sh" \
  "$INSTALL_DIR/scripts/rtsp2rtp_ffmpeg.sh"

echo "[4/8] creating venv and installing"
if [[ ! -d "$INSTALL_DIR/.venv" ]]; then
  python3 -m venv "$INSTALL_DIR/.venv"
fi
"$INSTALL_DIR/.venv/bin/pip" install --upgrade pip wheel >/dev/null
"$INSTALL_DIR/.venv/bin/pip" install -e "$INSTALL_DIR" >/dev/null
chown -R "$APP_USER:$APP_GROUP" "$INSTALL_DIR"

echo "[5/8] seeding env templates (idempotent) and tightening perms"
for f in xsens.env starfish.env video.env; do
  if [[ ! -f "$CONFIG_DIR/$f" ]]; then
    install -m 0640 "$REPO_DIR/systemd/env-templates/$f" "$CONFIG_DIR/$f"
    echo "  - installed $CONFIG_DIR/$f"
  else
    echo "  - keeping existing $CONFIG_DIR/$f"
  fi
  # Owner: API (write); group: consumer unit (read). Always re-apply,
  # even on existing files (admins may have set perms differently).
  chown "$APP_USER:$CONSUMER_USER" "$CONFIG_DIR/$f"
  chmod 0640 "$CONFIG_DIR/$f"
done
# config.json (if it exists already from a prior run) follows the same
# pattern but isn't readable by the consumer; only the API touches it.
if [[ -f "$CONFIG_DIR/config.json" ]]; then
  chown "$APP_USER:$APP_GROUP" "$CONFIG_DIR/config.json"
  chmod 0640 "$CONFIG_DIR/config.json"
fi

echo "[6/8] installing sudoers rule"
SUDOERS_DST="/etc/sudoers.d/usv-udp-router"
install -m 0440 -o root -g root "$REPO_DIR/systemd/usv-udp-router.sudoers" \
  "$SUDOERS_DST"
if ! visudo -cf "$SUDOERS_DST" >/dev/null; then
  echo "  - sudoers file failed validation; removing" >&2
  rm -f "$SUDOERS_DST"
  exit 1
fi
echo "  - $SUDOERS_DST validated"

echo "[7/8] installing systemd units"
install -m 0644 "$REPO_DIR/systemd/usv-udp-router.service" "$SYSTEMD_DIR/"
# Migrated service units. Existing units will be overwritten — back them up first.
for unit in xsens-nmea.service StarFish.service rtsp2rtp-local.service rtsp2rtp-sdp-http.service; do
  if [[ -f "$SYSTEMD_DIR/$unit" ]]; then
    cp -a "$SYSTEMD_DIR/$unit" "$SYSTEMD_DIR/$unit.bak.$(date -u +%Y%m%dT%H%M%SZ)"
  fi
  if [[ -f "$REPO_DIR/systemd/$unit" ]]; then
    install -m 0644 "$REPO_DIR/systemd/$unit" "$SYSTEMD_DIR/"
  fi
done

echo "[8/8] daemon-reload + enable"
systemctl daemon-reload
systemctl enable --now usv-udp-router.service
for unit in xsens-nmea.service StarFish.service rtsp2rtp-local.service rtsp2rtp-sdp-http.service; do
  systemctl enable "$unit" 2>/dev/null || true
  systemctl restart "$unit" || true
done

echo
echo "done. quick checks:"
echo "  curl -s http://127.0.0.1:8089/target-ip"
echo "  curl -s http://127.0.0.1:8089/status | jq ."
echo "  curl -s http://127.0.0.1:8089/video/stream | jq ."
echo "  journalctl -u usv-udp-router.service -f"
echo "  journalctl -u rtsp2rtp-local.service -u rtsp2rtp-sdp-http.service -f"
echo
echo "verify the API user has limited sudo:"
echo "  sudo -u usv-udp-router sudo -ln"
