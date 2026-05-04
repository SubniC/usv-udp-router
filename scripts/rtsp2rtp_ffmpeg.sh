#!/usr/bin/env bash
# Slim ffmpeg-only wrapper used by rtsp2rtp-local.service. The SDP HTTP
# server is run separately by rtsp2rtp-sdp-http.service so neither process
# orphans the other when systemd restarts the unit.
set -euo pipefail

: "${CAM_URL:?CAM_URL is required}"
: "${DST_IP:?DST_IP is required}"
: "${VPORT:=5600}"
: "${APORT:=5601}"
: "${SDP_PATH:?SDP_PATH is required}"

mkdir -p "$(dirname "$SDP_PATH")"
umask 022

# Mask credentials when echoing the source URL.
mask_url() {
  case "$1" in
    *@*) printf '%s@***' "${1%@*}" ;;
    *)   printf '%s' "$1" ;;
  esac
}
echo "[info] checking audio in: $(mask_url "$CAM_URL")"

if /usr/bin/ffprobe -v error -select_streams a:0 \
     -show_entries stream=codec_name -of csv=p=0 "$CAM_URL" | grep -q . ; then
  echo "[info] audio detected. V:RTP $DST_IP:$VPORT  A:RTP $DST_IP:$APORT"
  exec /usr/bin/ffmpeg -loglevel info -rtsp_transport tcp -stimeout 5000000 \
    -fflags nobuffer -flags low_delay \
    -i "$CAM_URL" \
    -map 0:v:0 -c:v copy \
    -f rtp "rtp://$DST_IP:$VPORT?pkt_size=1200" \
    -map 0:a:0 -c:a copy \
    -f rtp "rtp://$DST_IP:$APORT" \
    -sdp_file "$SDP_PATH"
else
  echo "[warn] no audio detected. V-only -> $DST_IP:$VPORT"
  exec /usr/bin/ffmpeg -loglevel info -rtsp_transport tcp -stimeout 5000000 \
    -fflags nobuffer -flags low_delay \
    -i "$CAM_URL" \
    -map 0:v:0 -c:v copy -an \
    -f rtp -sdp_file "$SDP_PATH" \
    "rtp://$DST_IP:$VPORT?pkt_size=1200"
fi
