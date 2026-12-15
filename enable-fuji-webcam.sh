#!/bin/bash

# Fuji X-T3 Webcam Enabler for Ubuntu Linux
# This script sets up your Fuji X-T3 camera as a webcam using gphoto2 and v4l2loopback

set -euo pipefail

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Fuji X-T2/3 Webcam Setup${NC}"
echo "======================================="

# Check if running as root for some operations
if [[ $EUID -eq 0 ]]; then
  echo -e "${RED}Please do not run this script as root/sudo${NC}"
  echo "The script will ask for sudo password when needed"
  exit 1
fi

# Function to check if a command exists
command_exists() {
  command -v "$1" >/dev/null 2>&1
}

# Step 1: Check and install dependencies
echo -e "\n${YELLOW}Step 1: Checking dependencies...${NC}"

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
  echo -e "${YELLOW}Installing required packages: ${DEPS_NEEDED[*]}${NC}"
  sudo apt update
  sudo apt install -y "${DEPS_NEEDED[@]}"
else
  echo -e "${GREEN}All dependencies are already installed${NC}"
fi

# Step 2: Load v4l2loopback kernel module. Reuse the existing device: meeting
# applications may hold it open, and unloading the module would interrupt them.
echo -e "\n${YELLOW}Step 2: Setting up v4l2loopback kernel module...${NC}"
if [ -c /dev/video2 ]; then
  echo -e "${GREEN}Using the existing /dev/video2 device.${NC}"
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
  echo -e "${RED}Error: /dev/video2 does not exist or is not writable.${NC}" >&2
  echo "Wait for the device to be registered, then rerun the script." >&2
  exit 1
fi

# Step 3: Detect camera
echo -e "\n${YELLOW}Step 3: Detecting Fuji X camera...${NC}"
echo "Please ensure your camera is:"
echo "  - Connected via USB"
echo "  - Powered on"
echo "  - Set to the correct USB mode (PC AUTO or USB TETHER)"
echo ""

# Try to detect camera, retry with user prompt if not found
MAX_RETRIES=5
RETRY_COUNT=0

while [ $RETRY_COUNT -lt $MAX_RETRIES ]; do
  if gphoto2 --auto-detect | grep -Ei "fuji|x-t[23]" >/dev/null 2>&1; then
    echo -e "${GREEN}Camera detected successfully!${NC}"
    break
  else
    if [ $RETRY_COUNT -eq 0 ]; then
      echo -e "${RED}Camera not detected!${NC}"
      echo ""
    fi

    echo -e "${YELLOW}Please:"
    echo "  1. Turn on your camera if it's off"
    echo "  2. Connect it via USB if not connected"
    echo "  3. Set USB mode to 'PC AUTO' or 'USB TETHER' in camera settings"
    echo -e "${NC}"
    read -p "Press Enter when ready to retry, or Ctrl+C to cancel... "

    RETRY_COUNT=$((RETRY_COUNT + 1))
  fi
done

# Final check
if ! gphoto2 --auto-detect | grep -Ei "fuji|x-t[23]" >/dev/null 2>&1; then
  echo -e "${RED}Error: Camera still not detected after $MAX_RETRIES attempts!${NC}"
  echo ""
  echo "Additional troubleshooting:"
  echo "  - Try a different USB cable or port"
  echo "  - Check camera battery level"
  echo "  - Run 'gphoto2 --auto-detect' to see what cameras are detected:"
  gphoto2 --auto-detect
  exit 1
fi

# Step 4: Kill any processes that might interfere
echo -e "\n${YELLOW}Step 4: Stopping processes that might interfere with camera...${NC}"
pkill -x gvfsd-gphoto2 2>/dev/null || true
# Give a previous capture time to release its PTP session before opening a new one.
sleep 5

# Step 5: Start the webcam stream
echo -e "\n${YELLOW}Step 5: Starting webcam stream...${NC}"
echo "Video device will be available at: /dev/video2"
echo "You can now use this camera in Google Meet, Zoom, etc."
echo -e "${GREEN}Press Ctrl+C to stop the stream${NC}"
echo ""

LOG_FILE=$(mktemp /tmp/fuji-webcam.XXXXXX.log)
echo "Capture diagnostics: $LOG_FILE"

# Keep the negotiated capture format when the current viewer disconnects.
{
  for second in {1..60}; do
    width=$(v4l2-ctl --device=/dev/video2 --get-fmt-video 2>/dev/null |
      sed -n 's|^[[:space:]]*Width/Height[[:space:]]*:[[:space:]]*1024/768$|yes|p')
    if [ "$width" = yes ]; then
      if v4l2-ctl --device=/dev/video2 --set-ctrl=keep_format=1; then
        echo -e "${GREEN}Camera initialized. You may open Google Meet now.${NC}"
      else
        echo -e "${RED}Could not keep the webcam format across viewer reconnects.${NC}" >&2
      fi
      exit
    fi
    sleep 1
  done
  echo -e "${RED}No video format was established within 60 seconds.${NC}" >&2
} &
format_watcher=$!

# One movie-capture session stays open for the lifetime of the webcam stream.
set +e
gphoto2 --debug --debug-logfile="$LOG_FILE" --stdout --capture-movie |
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
  echo -e "\n${YELLOW}Stream stopped${NC}"
  exit 0
fi
if [ "${stream_status[*]}" = "0 0" ]; then
  echo -e "\n${YELLOW}Stream stopped${NC}"
  exit 0
fi

echo -e "\n${RED}The camera stream stopped unexpectedly.${NC}" >&2
echo "Capture diagnostics: $LOG_FILE" >&2
echo "Power the camera off and on, then disconnect and reconnect its USB cable." >&2
exit 1
