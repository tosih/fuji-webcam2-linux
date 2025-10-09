#!/bin/bash

# Fuji X-T2 Webcam Enabler for Ubuntu Linux
# This script sets up your Fuji X-T2 camera as a webcam using gphoto2 and v4l2loopback

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Fuji X-T2 Webcam Setup${NC}"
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

# Step 2: Load v4l2loopback kernel module
echo -e "\n${YELLOW}Step 2: Setting up v4l2loopback kernel module...${NC}"

if ! lsmod | grep -q v4l2loopback; then
    # Check if v4l2loopback-dkms is installed
    if ! dpkg -l | grep -q v4l2loopback-dkms; then
        echo -e "${YELLOW}Installing v4l2loopback-dkms...${NC}"
        sudo apt install -y v4l2loopback-dkms
    fi

    echo "Loading v4l2loopback module..."
    sudo modprobe v4l2loopback devices=1 video_nr=2 card_label="Fuji X-T2" exclusive_caps=1
else
    echo -e "${GREEN}v4l2loopback module already loaded${NC}"
fi

# Step 3: Detect camera
echo -e "\n${YELLOW}Step 3: Detecting Fuji X-T2 camera...${NC}"
echo "Please ensure your camera is:"
echo "  - Connected via USB"
echo "  - Powered on"
echo "  - Set to the correct USB mode (PC AUTO or USB TETHER)"
echo ""

# Try to detect camera, retry with user prompt if not found
MAX_RETRIES=5
RETRY_COUNT=0

while [ $RETRY_COUNT -lt $MAX_RETRIES ]; do
    if gphoto2 --auto-detect | grep -i "fuji\|x-t2" > /dev/null 2>&1; then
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
if ! gphoto2 --auto-detect | grep -i "fuji\|x-t2" > /dev/null 2>&1; then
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
sudo pkill -f gvfs-gphoto2 2>/dev/null || true
sudo pkill -f gphoto2 2>/dev/null || true
sleep 1

# Step 5: Start the webcam stream
echo -e "\n${YELLOW}Step 5: Starting webcam stream...${NC}"
echo "Video device will be available at: /dev/video2"
echo "You can now use this camera in Google Meet, Zoom, etc."
echo -e "${GREEN}Press Ctrl+C to stop the stream${NC}"
echo ""

# Start streaming using gphoto2 and ffmpeg
gphoto2 --stdout --capture-movie | \
    ffmpeg -i - -vcodec rawvideo -pix_fmt yuyv422 -color_range jpeg -f v4l2 /dev/video2

echo -e "\n${YELLOW}Stream stopped${NC}"
