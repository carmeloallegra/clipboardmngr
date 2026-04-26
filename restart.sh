#!/bin/bash
echo "Restarting QuickClip service..."
systemctl --user restart quickclip.service
if [ $? -eq 0 ]; then
    echo "✅ Restarted successfully."
    echo "Showing last 5 lines of logs:"
    journalctl --user -u quickclip.service -n 5 --no-pager
else
    echo "❌ Restart failed."
fi
