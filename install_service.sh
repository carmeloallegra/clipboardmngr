#!/bin/bash

# QuickClip Service Installer

SERVICE_NAME="quickclip.service"
REPO_DIR=$(pwd)
SERVICE_FILE="$REPO_DIR/$SERVICE_NAME"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"

echo "Installing QuickClip as a systemd user service..."

# 1. Check if service file exists in current directory
if [ ! -f "$SERVICE_FILE" ]; then
    echo "Error: $SERVICE_NAME not found in current directory."
    exit 1
fi

# 2. Create systemd user directory
mkdir -p "$SYSTEMD_USER_DIR"
echo "Created $SYSTEMD_USER_DIR"

# 3. Create symbolic link (using absolute path)
TARGET_LINK="$SYSTEMD_USER_DIR/$SERVICE_NAME"
ln -sf "$SERVICE_FILE" "$TARGET_LINK"
echo "Linked $SERVICE_FILE -> $TARGET_LINK"

# 4. Reload systemd
systemctl --user daemon-reload
echo "Reloaded systemd user daemon"

# 5. Enable and start service
systemctl --user enable --now "$SERVICE_NAME"
echo "Enabled and started $SERVICE_NAME"

# 6. Check status
if systemctl --user is-active --quiet "$SERVICE_NAME"; then
    echo "✅ QuickClip service is running successfully!"
    echo "You can view logs with: journalctl --user -u $SERVICE_NAME -f"
else
    echo "❌ Service failed to start. Check logs with: journalctl --user -u $SERVICE_NAME -e"
fi
