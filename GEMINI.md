# QuickClip

## Project Overview
QuickClip is a lightweight, high-performance clipboard manager for Linux desktop environments. It is built using Python, GTK 4, and libadwaita to provide a modern, seamless user interface that integrates well with GNOME and other desktop environments. 

### Architecture & Technologies
- **Language**: Python 3
- **GUI Framework**: GTK 4.0 & libadwaita 1 (via PyGObject / `gi.repository`)
- **Database**: SQLite3
  - Optimized for concurrency using Write-Ahead Logging (WAL).
  - Implements Full Text Search (FTS5) for fast history searching.
  - Thread-safe access using `threading.Lock`.
- **Concurrency**: `concurrent.futures.ThreadPoolExecutor` is used to offload database operations and avoid blocking the GTK main UI thread. `GLib.idle_add` is used to update the UI from background threads.
- **Data Model**: Uses `Gio.ListStore` and `Gtk.FilterListModel` for an efficient, auto-updating, and easily filterable UI list.

## Building and Running

### Prerequisites
Make sure you have the required GTK 4 and libadwaita bindings installed:
```bash
# Depending on your distribution, something like:
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1
```

### Running the Application
You can run the application directly using Python:
```bash
python3 quickclip.py
```

### Running Tests
The project uses the standard `unittest` framework. To run the tests:
```bash
python3 -m unittest test_quickclip.py test_ui.py
```

### Installing as a Systemd Service
QuickClip is designed to run in the background. It comes with a script to install it as a systemd user service:
```bash
./install_service.sh
```

Once installed, you can manage the service and view logs:
```bash
systemctl --user status quickclip.service
systemctl --user start quickclip.service
systemctl --user stop quickclip.service
journalctl --user -u quickclip.service -f
```

## Development Conventions
- **UI Responsiveness**: Never block the main GTK thread. Any database I/O or heavy operations must be submitted to the `ThreadPoolExecutor` and UI updates pushed back via `GLib.idle_add`.
- **Testing**: Tests are written using the standard `unittest` module. Logic tests (`test_quickclip.py`) test the database and logic components. UI tests (`test_ui.py`) test GTK components in a headless/mocked application context.
- **Logging**: Standard Python logging is used. Use the configured `logger` ("QuickClip") for outputting debug and error information.
- **GObject Models**: Rely on `GObject` wrappers (e.g., `ClipboardItem`) and Gio List models (`Gio.ListStore`) instead of manually iterating and building widgets for the list box, to ensure optimal performance.