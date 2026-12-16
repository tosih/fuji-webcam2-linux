#!/bin/bash

# Fuji X-T3 Webcam Enabler for Ubuntu Linux
# This script sets up your Fuji X-T3 camera as a webcam using gphoto2 and v4l2loopback

set -euo pipefail

# Moderate color and helpers keep interactive output readable without changing
# the camera's setup or stream behavior. Disable decoration with NO_COLOR or
# when stdout is not a terminal.
if [[ -t 1 && -z "${NO_COLOR:-}" ]]; then
  BOLD=$'\033[1m'
  DIM=$'\033[2m'
  RED=$'\033[31m'
  GREEN=$'\033[32m'
  YELLOW=$'\033[33m'
  CYAN=$'\033[36m'
  NC=$'\033[0m'
else
  BOLD="" DIM="" RED="" GREEN="" YELLOW="" CYAN="" NC=""
fi

show_header() {
  echo
  printf '%s%s   F U J I   W E B C A M%s\n' "$BOLD" "$CYAN" "$NC"
  printf '   %sX-T2 / X-T3  ·  XGA 1024 × 768  ·  USB%s\n' "$DIM" "$NC"
  printf '   ────────────────────────────────────────────\n'
}

show_step() {
  printf '\n%s%02d%s  %s%s%s\n' "$DIM" "$1" "$NC" "$BOLD" "$2" "$NC"
}

show_success() {
  printf '   %s✓%s %s\n' "$GREEN" "$NC" "$1"
}

show_detail() {
  printf '   %s·%s %s\n' "$DIM" "$NC" "$1"
}

show_error() {
  printf '   %s✗%s %s\n' "$RED" "$NC" "$1" >&2
}

show_header
# Check if running as root for some operations
if [[ $EUID -eq 0 ]]; then
  show_error "Please run this as your normal user, not with sudo."
  show_detail "The script will request administrator permission only when needed."
  exit 1
fi

# Function to check if a command exists
command_exists() {
  command -v "$1" >/dev/null 2>&1
}

# Step 1: Check and install dependencies
show_step 1 "Check capture tools"

DEPS_NEEDED=()

if ! command_exists gphoto2; then
  DEPS_NEEDED+=("gphoto2")
fi

if ! command_exists ffmpeg; then
  DEPS_NEEDED+=("ffmpeg")
fi

if ! command_exists v4l2-ctl; then
  DEPS_NEEDED+=("v4l-utils")
fi

if [ ${#DEPS_NEEDED[@]} -gt 0 ]; then
  show_detail "Installing: ${DEPS_NEEDED[*]}"
  sudo apt update
  sudo apt install -y "${DEPS_NEEDED[@]}"
else
  show_success "gphoto2, FFmpeg, and v4l2-ctl are ready"
fi

# Step 2: Load v4l2loopback kernel module. Reuse the existing device: meeting
# applications may hold it open, and unloading the module would interrupt them.
show_step 2 "Prepare the virtual camera"
if [ -c /dev/video2 ]; then
  show_success "Reusing /dev/video2 without interrupting connected applications"
else
  sudo modprobe v4l2loopback devices=1 video_nr=2 card_label="Fuji X" exclusive_caps=1
fi
# Wait for udev to grant the active user access before configuring the device.
for _ in {1..25}; do
  if [ -w /dev/video2 ]; then
    break
  fi
  sleep 0.2
done
if [ ! -w /dev/video2 ]; then
  show_error "/dev/video2 does not exist or is not writable."
  show_detail "Wait for the device to register, then run the script again."
  exit 1
fi

# Step 3: Detect camera
show_step 3 "Connect the camera"
show_detail "Connect over USB, power on, and select PC AUTO or USB TETHER"

# Try to detect camera, retry with user prompt if not found
MAX_RETRIES=5
RETRY_COUNT=0

while [ $RETRY_COUNT -lt $MAX_RETRIES ]; do
  if gphoto2 --auto-detect | grep -Ei "fuji|x-t[23]" >/dev/null 2>&1; then
    show_success "Fuji X camera detected"
    break
  else
    if [ "$RETRY_COUNT" -eq 0 ]; then
      show_error "No Fuji X camera detected."
    fi
    show_detail "Check power, USB connection, and PC AUTO / USB TETHER mode"
    read -r -p "   Press Enter to retry  ·  Ctrl+C to cancel "
    RETRY_COUNT=$((RETRY_COUNT + 1))
  fi
done

# Final check
if ! gphoto2 --auto-detect | grep -Ei "fuji|x-t[23]" >/dev/null 2>&1; then
  show_error "Camera not detected after $MAX_RETRIES attempts."
  show_detail "Try another USB port/cable and check the camera battery."
  show_detail "Camera detection results:"
  gphoto2 --auto-detect
  exit 1
fi

# Step 4: Kill any processes that might interfere
show_step 4 "Release the camera interface"
show_detail "Allowing the previous PTP capture session to close"
pkill -x gvfsd-gphoto2 2>/dev/null || true
# Give a previous capture time to release its PTP session before opening a new one.
sleep 5

# Step 5: Start the webcam stream
show_step 5 "Capture"
printf "   %sDEVICE%s  /dev/video2\n" "$DIM" "$NC"
printf "   %sFORMAT%s  XGA 1024 × 768  ·  YUYV\n" "$DIM" "$NC"
printf "   %sSTATUS%s  %sConnecting…%s\n" "$DIM" "$NC" "$YELLOW" "$NC"
printf "   %sKeep this terminal open  ·  Ctrl+C to stop%s\n" "$DIM" "$NC"

# Keep normal gphoto2 messages visible without writing raw USB/JPEG debug logs.

# Keep the negotiated capture format when the current viewer disconnects.
{
  for second in {1..60}; do
    width=$(v4l2-ctl --device=/dev/video2 --get-fmt-video 2>/dev/null |
      sed -n 's|^[[:space:]]*Width/Height[[:space:]]*:[[:space:]]*1024/768$|yes|p')
    if [ "$width" = yes ]; then
      if v4l2-ctl --device=/dev/video2 --set-ctrl=keep_format=1; then
        printf '\n   %s● LIVE%s  %sCamera initialized. Open Meet or Zoom now.%s\n' "$GREEN" "$NC" "$BOLD" "$NC"
        show_detail "Your format stays active when a meeting viewer disconnects."
      else
        show_error "Could not retain the webcam format across viewer reconnects."
      fi
      exit
    fi
    sleep 1
  done
  show_error "No video format was established within 60 seconds."
} &
format_watcher=$!

# One movie-capture session stays open for the lifetime of the webcam stream.
set +e
gphoto2 --stdout --capture-movie |
  ffmpeg -hide_banner -loglevel warning -f mjpeg -i pipe:0 \
    -vcodec rawvideo -pix_fmt yuyv422 -color_range jpeg \
    -f v4l2 /dev/video2
stream_status=("${PIPESTATUS[@]}")
if kill -0 "$format_watcher" 2>/dev/null; then
  kill "$format_watcher" 2>/dev/null || true
fi
wait "$format_watcher" 2>/dev/null || true
set -e

if [ "${stream_status[1]}" -eq 130 ] || [ "${stream_status[1]}" -eq 255 ]; then
  printf '\n   %sStream stopped. Camera disconnected from the virtual device.%s\n' "$DIM" "$NC"
  exit 0
fi
if [ "${stream_status[*]}" = "0 0" ]; then
  printf '\n   %sStream stopped. Camera disconnected from the virtual device.%s\n' "$DIM" "$NC"
  exit 0
fi

show_error "The camera stream stopped unexpectedly."
show_detail "No raw debug log is written; capture errors appear in this terminal."
show_detail "Power the camera off, reconnect its USB cable, then start again."
exit 1
