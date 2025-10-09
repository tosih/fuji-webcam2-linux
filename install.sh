#!/bin/bash

# Installation script for Fuji X-T2 Webcam GTK App

set -e

echo "Installing Fuji X-T2 Webcam GTK App..."
echo "======================================"

# Check for Python 3 and GTK
echo "Checking dependencies..."
if ! command -v python3 &> /dev/null; then
    echo "Installing Python 3..."
    sudo apt update
    sudo apt install -y python3
fi

# Install GTK and GObject introspection
echo "Installing GTK dependencies..."
sudo apt install -y python3-gi python3-gi-cairo gir1.2-gtk-3.0

# Make the Python script executable
chmod +x fuji-webcam-gtk.py

# Update desktop file with correct path
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
sed -i "s|Exec=.*|Exec=${SCRIPT_DIR}/fuji-webcam-gtk.py|g" fuji-webcam.desktop

# Install desktop file
echo "Installing desktop entry..."
mkdir -p ~/.local/share/applications
cp fuji-webcam.desktop ~/.local/share/applications/

# Update desktop database
if command -v update-desktop-database &> /dev/null; then
    update-desktop-database ~/.local/share/applications/
fi

echo ""
echo "Installation complete!"
echo ""
echo "You can now:"
echo "  1. Run the app from your application menu (search for 'Fuji X-T2 Webcam')"
echo "  2. Or run it directly: ./fuji-webcam-gtk.py"
echo ""
echo "Note: The app will request administrator privileges when needed."
