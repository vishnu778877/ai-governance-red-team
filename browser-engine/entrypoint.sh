#!/bin/bash
set -u

# Ensure directories/locks don't block restarts
mkdir -p /tmp/.X11-unix 2>/dev/null || true
chmod 1777 /tmp/.X11-unix 2>/dev/null || true
rm -f /tmp/.X99-lock 2>/dev/null || true
rm -f /tmp/.X11-unix/X99 2>/dev/null || true

wait_for_x99() {
  for _ in $(seq 1 50); do
    [ -S /tmp/.X11-unix/X99 ] && return 0
    sleep 0.2
  done
  echo "[entrypoint] Xvfb :99 never came up" >&2
  return 1
}

wait_for_port() {
  local port=$1
  for _ in $(seq 1 50); do
    (echo > /dev/tcp/127.0.0.1/"$port") 2>/dev/null && return 0
    sleep 0.2
  done
  echo "[entrypoint] port $port never opened" >&2
  return 1
}

start_xvfb() {
  Xvfb :99 -screen 0 1920x1080x24 -ac +extension GLX +render -noreset \
    >>/tmp/xvfb.log 2>&1 &
  XVFB_PID=$!
}

start_x11vnc() {
  x11vnc -display :99 -nopw -listen 0.0.0.0 -forever -shared -rfbport 5900 \
    >>/tmp/x11vnc.log 2>&1 &
  X11VNC_PID=$!
}

start_websockify() {
  websockify --web /usr/share/novnc 6080 localhost:5900 \
    >>/tmp/websockify.log 2>&1 &
  WS_PID=$!
}

echo "[*] Starting Xvfb on display :99..."
start_xvfb
wait_for_x99 || exit 1
export DISPLAY=:99

echo "[*] Starting x11vnc..."
start_x11vnc
wait_for_port 5900 || exit 1

echo "[*] Starting noVNC on port 6080..."
start_websockify
wait_for_port 6080 || exit 1

echo "[*] Live video at: http://localhost:6080/vnc_lite.html?autoconnect=true&resize=scale"

# Supervisor: respawn any VNC component that dies. Uses pgrep (ignores zombies).
# Docker's init:true (tini) reaps orphaned children so zombies don't linger.
is_alive() { pgrep -f "$1" >/dev/null 2>&1; }

(
  while true; do
    sleep 5
    if ! is_alive '^Xvfb :99'; then
      echo "[supervisor] Xvfb died, restarting" >&2
      rm -f /tmp/.X99-lock /tmp/.X11-unix/X99
      start_xvfb
      wait_for_x99 || true
    fi
    if ! is_alive '^x11vnc -display :99'; then
      echo "[supervisor] x11vnc died, restarting" >&2
      start_x11vnc
      wait_for_port 5900 || true
    fi
    if ! is_alive 'websockify.*6080'; then
      echo "[supervisor] websockify died, restarting" >&2
      start_websockify
      wait_for_port 6080 || true
    fi
  done
) &

echo "[*] Starting browser-use API server..."
exec python api_server.py
