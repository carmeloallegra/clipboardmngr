import sys
import os
import time
import signal
import sqlite3
import uuid
import logging
import re
import threading
import concurrent.futures
from datetime import datetime
from typing import Optional, List, Dict, Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Pango', '1.0')
from gi.repository import Gtk, Gdk, GLib, Gio, Adw, Pango, GObject

# --- Configuration ---
MAX_HISTORY_ITEMS = 100
DISPLAY_TEXT_LIMIT = 300
DB_FOLDER = os.path.join(GLib.get_user_config_dir(), "quickclip")
DB_PATH = os.environ.get("QUICKCLIP_DB_PATH", os.path.join(DB_FOLDER, "history.db"))

# --- Logging Setup ---
logging.basicConfig(
    level=logging.INFO,
    format='[%(levelname)s] %(threadName)s - %(message)s'
)
logger = logging.getLogger("QuickClip")

class ClipboardItem(GObject.Object):
    """
    GObject wrapper for clipboard data.
    This allows us to store our data in a Gio.ListStore (GTK's native data structure),
    enabling powerful features like auto-sorting and filtering without manual UI management.
    """
    __gtype_name__ = 'ClipboardItem'

    def __init__(self, item_id: str, content: str, timestamp: float, pinned: bool, time_str: str):
        super().__init__()
        self.item_id = item_id
        self.content = content
        self.timestamp = timestamp
        self.pinned = pinned
        self.time_str = time_str

class ClipboardDatabase:
    """
    SQLite database handler.
    """
    
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or os.environ.get("QUICKCLIP_DB_PATH", DB_PATH)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        
        # Threading lock for database access
        self._lock = threading.Lock()
        
        # Connect to DB
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.init_database()
    
    def init_database(self):
        """Initialize database schema and optimize for performance (WAL mode)."""
        with self._lock:
            try:
                # Write Ahead Logging (WAL) significantly improves concurrency
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA synchronous=NORMAL")
                
                self.conn.execute('''
                    CREATE TABLE IF NOT EXISTS clipboard_history (
                        id TEXT PRIMARY KEY,
                        content TEXT NOT NULL,
                        timestamp REAL NOT NULL,
                        pinned INTEGER DEFAULT 0,
                        created_at TEXT NOT NULL,
                        app_name TEXT,
                        content_type TEXT DEFAULT 'text'
                    )
                ''')
                
                # Indexes for fast retrieval
                self.conn.execute('CREATE INDEX IF NOT EXISTS idx_timestamp ON clipboard_history(timestamp DESC)')
                self.conn.execute('CREATE INDEX IF NOT EXISTS idx_pinned ON clipboard_history(pinned DESC, timestamp DESC)')
                
                # Full Text Search (FTS5) setup
                self._init_fts()
                
                self.conn.commit()
            except sqlite3.Error as e:
                logger.error(f"Database init error: {e}")

    def _init_fts(self):
        """Helper to setup FTS5 virtual tables and triggers."""
        # Check if FTS table exists
        cursor = self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='clipboard_fts'")
        if not cursor.fetchone():
            logger.info("Initializing FTS5 search index...")
            self.conn.execute('''
                CREATE VIRTUAL TABLE clipboard_fts USING fts5(
                    content, 
                    content='clipboard_history', 
                    content_rowid='rowid'
                )
            ''')
            # Triggers to keep FTS index automatically synced with main table
            self.conn.execute('''
                CREATE TRIGGER clipboard_ai AFTER INSERT ON clipboard_history BEGIN
                    INSERT INTO clipboard_fts(rowid, content) VALUES (new.rowid, new.content);
                END;
            ''')
            self.conn.execute('''
                CREATE TRIGGER clipboard_ad AFTER DELETE ON clipboard_history BEGIN
                    INSERT INTO clipboard_fts(clipboard_fts, rowid, content) VALUES('delete', old.rowid, old.content);
                END;
            ''')
            self.conn.execute('''
                CREATE TRIGGER clipboard_au AFTER UPDATE ON clipboard_history BEGIN
                    INSERT INTO clipboard_fts(clipboard_fts, rowid, content) VALUES('delete', old.rowid, old.content);
                    INSERT INTO clipboard_fts(rowid, content) VALUES (new.rowid, new.content);
                END;
            ''')
            # Initial index population
            self.conn.execute("INSERT INTO clipboard_fts(clipboard_fts) VALUES('rebuild')")

    def add_item(self, content: str) -> Optional[str]:
        """
        Adds item to DB. If it exists, brings it to the top (updates timestamp).
        Returns the Item ID.
        """
        timestamp = time.time()
        
        with self._lock:
            try:
                # Deduplication logic:
                # If content exists, we just update its timestamp to bring it to top.
                cursor = self.conn.execute('SELECT id FROM clipboard_history WHERE content = ?', (content,))
                existing = cursor.fetchone()
                
                if existing:
                    item_id = existing['id']
                    self.conn.execute('UPDATE clipboard_history SET timestamp = ? WHERE id = ?', (timestamp, item_id))
                else:
                    item_id = str(uuid.uuid4())
                    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self.conn.execute('''
                        INSERT INTO clipboard_history (id, content, timestamp, created_at, pinned)
                        VALUES (?, ?, ?, ?, 0)
                    ''', (item_id, content, timestamp, created_at))
                
                # Cleanup old items
                # We calculate count of unpinned items and delete the excess
                cursor = self.conn.execute('SELECT COUNT(*) FROM clipboard_history WHERE pinned = 0')
                unpinned_count = cursor.fetchone()[0]
                
                if unpinned_count > MAX_HISTORY_ITEMS:
                    excess = unpinned_count - MAX_HISTORY_ITEMS
                    self.conn.execute('''
                        DELETE FROM clipboard_history
                        WHERE id IN (
                            SELECT id FROM clipboard_history
                            WHERE pinned = 0
                            ORDER BY timestamp ASC
                            LIMIT ?
                        )
                    ''', (excess,))
                
                self.conn.commit()
                return item_id
                
            except sqlite3.Error as e:
                logger.error(f"Database add error: {e}")
                self.conn.rollback()
                return None

    def get_all_items(self) -> List[Dict[str, Any]]:
        """Fetch all items. Filtering is now done in memory by the UI model for speed."""
        with self._lock:
            try:
                query = 'SELECT id, content, timestamp, pinned FROM clipboard_history ORDER BY pinned DESC, timestamp DESC'
                cursor = self.conn.execute(query)
                rows = cursor.fetchall()
                
                results = []
                for row in rows:
                    item = dict(row)
                    try:
                        dt = datetime.fromtimestamp(item['timestamp'])
                        item['time'] = dt.strftime('%H:%M')
                    except (ValueError, OSError):
                        item['time'] = "??"
                    results.append(item)
                    
                return results
            except sqlite3.Error as e:
                logger.error(f"Database get error: {e}")
                return []
    
    def toggle_pin(self, item_id: str):
        with self._lock:
            try:
                self.conn.execute('UPDATE clipboard_history SET pinned = 1 - pinned WHERE id = ?', (item_id,))
                self.conn.commit()
            except sqlite3.Error as e:
                logger.error(f"Database pin error: {e}")
                self.conn.rollback()
    
    def clear_unpinned(self):
        with self._lock:
            try:
                self.conn.execute('DELETE FROM clipboard_history WHERE pinned = 0')
                self.conn.commit()
            except sqlite3.Error as e:
                logger.error(f"Database clear error: {e}")
                self.conn.rollback()

    def delete_item(self, item_id: str):
        with self._lock:
            try:
                self.conn.execute('DELETE FROM clipboard_history WHERE id = ?', (item_id,))
                self.conn.commit()
            except sqlite3.Error as e:
                logger.error(f"Database delete error: {e}")
                self.conn.rollback()


class QuickClipApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id='com.melo.quickclip',
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.db = ClipboardDatabase()
        self.last_added_text = None
        self.is_incognito = False
        
        # IMPROVEMENT: ThreadPoolExecutor
        # We use a single worker thread for all database writes.
        # This ensures the UI thread is never blocked by SQLite operations.
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="DBWorker")

    def do_activate(self):
        if not hasattr(self, 'win'):
            self.win = QuickClipWindow(application=self)
            
            self.display = Gdk.Display.get_default()
            self.clipboard = self.display.get_clipboard()
            self.clipboard.connect("changed", self.on_clipboard_changed)
            
            # Monitor primary selection (Linux middle-click paste) if available
            self.primary = self.display.get_primary_clipboard()
            if self.primary:
                self.primary.connect("changed", self.on_primary_changed)
            
            # Actions
            self.create_action("toggle", self.on_toggle_action)
            self.create_action("quit", self.on_quit_action)
            
            # Polling backup (sometimes clipboard signals are missed)
            self.poll_timer_id = GLib.timeout_add(1500, self.poll_clipboard)
            
            # Debounce timer for UI reloads
            self.reload_debounce_id = 0
            # Debounce timer for primary selection
            self.primary_debounce_id = 0
        
        self.toggle_window()

    def toggle_window(self):
        if self.win.is_visible():
            self.win.hide()
        else:
            self.win.present()
            # Reload data when showing window to ensure freshness
            self.reload_data_background()
            # Auto-focus the search entry for immediate typing
            GLib.idle_add(lambda: (self.win.search_entry.grab_focus(), False)[1])

    def create_action(self, name, callback):
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)

    def do_command_line(self, command_line):
        self.activate()
        return 0

    def on_toggle_action(self, action, parameter):
        self.toggle_window()

    def on_quit_action(self, action, parameter):
        self.quit()

    def poll_clipboard(self):
        formats = self.clipboard.get_formats()
        if formats.contain_mime_type("text/plain") or formats.contain_mime_type("UTF8_STRING"):
            self.clipboard.read_text_async(None, self.on_text_read)
        return True

    def on_primary_changed(self, primary):
        if self.primary_debounce_id:
            GLib.source_remove(self.primary_debounce_id)
        self.primary_debounce_id = GLib.timeout_add(300, self._throttled_primary_read, primary)

    def _throttled_primary_read(self, primary):
        self.primary_debounce_id = 0
        self.on_clipboard_changed(primary)
        return False

    def on_clipboard_changed(self, clipboard):
        formats = clipboard.get_formats()
        if formats.contain_mime_type("text/plain") or formats.contain_mime_type("UTF8_STRING"):
            clipboard.read_text_async(None, self.on_text_read)

    def on_text_read(self, clipboard, result):
        try:
            text = clipboard.read_text_finish(result)
            if not text or text == self.last_added_text:
                return

            self.last_added_text = text
            if self.is_incognito:
                return

            self.executor.submit(self._background_add_item, text)

        except Exception as e:
            err_msg = str(e).lower()
            if "no compatible transfer format" in err_msg or "not supported" in err_msg:
                pass
            else:
                logger.error(f"Clipboard read error: {e}")

    def _background_add_item(self, text):
        item_id = self.db.add_item(text)
        if item_id:
            GLib.idle_add(self.schedule_reload)

    def schedule_reload(self):
        if self.reload_debounce_id:
            GLib.source_remove(self.reload_debounce_id)
        self.reload_debounce_id = GLib.timeout_add(150, self.reload_data_background)
        return False

    def reload_data_background(self):
        """Triggers a background fetch of all items if window is visible."""
        self.reload_debounce_id = 0
        
        # OPTIMIZATION: If the window is hidden, don't bother updating the UI model yet.
        # It will be updated when the window is shown (in toggle_window).
        if hasattr(self, 'win') and not self.win.is_visible():
            return False

        self.executor.submit(self._fetch_and_update_ui)
        return False

    def _fetch_and_update_ui(self):
        """Runs in background: gets data, then schedules UI update."""
        items = self.db.get_all_items()
        # Pass data back to main thread
        GLib.idle_add(self.win.update_model, items)

    def copy_to_system(self, text):
        """Copies text to system clipboard without re-triggering our listener."""
        self.last_added_text = text
        content_provider = Gdk.ContentProvider.new_for_value(text)
        self.clipboard.set_content(content_provider)


class QuickClipWindow(Gtk.ApplicationWindow):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        self.set_title("QuickClip")
        self.set_default_size(450, 600)
        self.set_decorated(False)
        self.set_resizable(True)
        
        self.setup_shortcuts()
        self.setup_key_controller()
        self.setup_ui()
        self.apply_custom_style()

    def setup_key_controller(self):
        # Global key controller for the window
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self.on_key_pressed)
        self.add_controller(key_controller)

    def on_key_pressed(self, controller, keyval, keycode, state):
        row = self.list_box.get_selected_row()
        if not row:
            return False
            
        item = row.item
        
        # Delete Key or Backspace -> Remove item
        if keyval == Gdk.KEY_Delete or keyval == Gdk.KEY_BackSpace:
            self.on_delete_clicked(None, item.item_id)
            return True
            
        # Ctrl + P -> Toggle Pin
        is_ctrl = (state & Gdk.ModifierType.CONTROL_MASK)
        if is_ctrl and (keyval == Gdk.KEY_p or keyval == Gdk.KEY_P):
            self.on_pin_clicked(None, item.item_id)
            return True
            
        return False

    def on_search_key_pressed(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Down:
            # Move focus to list box
            self.list_box.grab_focus()
            row = self.list_box.get_row_at_index(0)
            if row:
                self.list_box.select_row(row)
            return True
        return False

    def on_search_activated(self, entry):
        # Copy first item if available
        row = self.list_box.get_row_at_index(0)
        if row:
            self.on_row_activated(self.list_box, row)

    def setup_ui(self):
        # Toast Overlay for notifications
        self.toast_overlay = Adw.ToastOverlay()
        self.set_child(self.toast_overlay)

        self.main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.main_box.add_css_class("overlay-window")
        self.toast_overlay.set_child(self.main_box)

        # --- Header ---
        self.header = Adw.HeaderBar()
        self.header.set_show_start_title_buttons(False)
        self.header.set_show_end_title_buttons(False)
        
        title_label = Gtk.Label(label="Clipboard Manager")
        title_label.add_css_class("title-4")
        self.header.set_title_widget(title_label)
        
        # Incognito Toggle
        self.incognito_btn = Gtk.ToggleButton(icon_name="user-secret-symbolic")
        self.incognito_btn.set_tooltip_text("Incognito Mode (Don't save new items)")
        self.incognito_btn.connect("toggled", self.on_incognito_toggled)
        self.header.pack_start(self.incognito_btn)

        clear_btn = Gtk.Button(icon_name="edit-clear-all-symbolic")
        clear_btn.set_tooltip_text("Clear non-pinned items")
        clear_btn.connect("clicked", self.on_clear_clicked)
        self.header.pack_end(clear_btn)
        self.main_box.append(self.header)

        # --- Search ---
        search_bar_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        search_bar_box.set_margin_start(12)
        search_bar_box.set_margin_end(12)
        search_bar_box.set_margin_bottom(8)
        
        self.search_entry = Gtk.SearchEntry(placeholder_text="Search history...")
        self.search_entry.set_hexpand(True)
        # We hook into search-changed to filter the ListModel in real-time
        self.search_entry.connect("search-changed", self.on_search_changed)
        self.search_entry.connect("activate", self.on_search_activated)
        
        # Key controller for Search Entry to handle Arrow Down
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self.on_search_key_pressed)
        self.search_entry.add_controller(key_ctrl)
        
        search_bar_box.append(self.search_entry)
        self.main_box.append(search_bar_box)

        # --- List Container ---
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        self.main_box.append(scrolled)

        # IMPROVEMENT: Setup List Model
        # 1. The Store: Holds the actual data objects
        self.store = Gio.ListStore(item_type=ClipboardItem)
        
        # 2. The Filter: Logic to hide/show items
        self.filter = Gtk.CustomFilter.new(self.filter_func)
        
        # 3. The Model: Combines Store + Filter
        self.filter_model = Gtk.FilterListModel(model=self.store, filter=self.filter)

        # 4. The View: Gtk.ListBox bound to the model
        self.list_box = Gtk.ListBox()
        self.list_box.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list_box.add_css_class("custom-list")
        self.list_box.set_margin_start(12)
        self.list_box.set_margin_end(12)
        self.list_box.set_margin_bottom(12)
        
        # Bind the model to the listbox. 
        # 'create_row_widget' is called automatically for every item in the model.
        self.list_box.bind_model(self.filter_model, self.create_row_widget)
        
        self.list_box.connect("row-activated", self.on_row_activated)
        scrolled.set_child(self.list_box)

        # --- Footer ---
        footer_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        footer_box.set_halign(Gtk.Align.END)
        footer_box.set_valign(Gtk.Align.END)
        
        hint_label = Gtk.Label(label="Win+V to toggle • Esc to close")
        hint_label.add_css_class("dim-label")
        hint_label.add_css_class("caption")
        hint_label.set_margin_start(12)
        hint_label.set_margin_bottom(8)
        hint_label.set_hexpand(True)
        hint_label.set_halign(Gtk.Align.START)
        footer_box.append(hint_label)
        
        resize_handle = Gtk.Image.new_from_icon_name("window-resize-symbolic")
        resize_handle.set_opacity(0.3)
        resize_handle.set_margin_end(4)
        resize_handle.set_margin_bottom(4)
        resize_handle.set_cursor(Gdk.Cursor.new_from_name("se-resize", None))
        
        resize_gesture = Gtk.GestureClick()
        resize_gesture.connect("pressed", self.on_resize_handle_pressed)
        resize_handle.add_controller(resize_gesture)
        
        footer_box.append(resize_handle)
        self.main_box.append(footer_box)

        self.connect("notify::is-active", self.on_active_changed)

    def on_incognito_toggled(self, btn):
        self.get_application().is_incognito = btn.get_active()
        if btn.get_active():
            self.show_toast("Incognito Mode Enabled")
        else:
            self.show_toast("Incognito Mode Disabled")

    def show_toast(self, message):
        toast = Adw.Toast.new(message)
        self.toast_overlay.add_toast(toast)

    def setup_shortcuts(self):
        for key in ["Escape", "<Control>w"]:
            trigger = Gtk.ShortcutTrigger.parse_string(key)
            action = Gtk.CallbackAction.new(lambda *_: self.get_application().toggle_window())
            shortcut = Gtk.Shortcut.new(trigger, action)
            controller = Gtk.ShortcutController()
            controller.add_shortcut(shortcut)
            self.add_controller(controller)

    def apply_custom_style(self):
        css_provider = Gtk.CssProvider()
        css_text = """
            .overlay-window {
                background-color: @window_bg_color;
                border: 1px solid @borders;
                border-radius: 12px;
                box-shadow: 0 10px 40px rgba(0, 0, 0, 0.4);
            }
            .caption { font-size: 0.75rem; font-weight: bold; }
            .pin-button { min-width: 32px; min-height: 32px; padding: 0; }
            .pinned-item { background-color: alpha(@accent_color, 0.1); }
            .pinned-item label { color: @accent_color; font-weight: bold; }
            headerbar { background: transparent; border: none; min-height: 40px; }
            .custom-list row {
                border-bottom: 1px solid alpha(@borders, 0.5);
                padding: 5px;
                background-color: @view_bg_color;
            }
        """
        css_provider.load_from_data(css_text.encode('utf-8'))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def update_model(self, items: List[Dict]):
        """
        Called from main thread via idle_add.
        Replaces the content of the ListStore atomically using splice.
        Reuses existing GObject instances if IDs match to save memory.
        """
        # 1. Map existing items by ID for reuse
        existing_map = {}
        n = self.store.get_n_items()
        for i in range(n):
            item = self.store.get_item(i)
            existing_map[item.item_id] = item

        new_gobjects = []
        for i in items:
            item_id = i['id']
            if item_id in existing_map:
                # Reuse existing object, update properties
                obj = existing_map[item_id]
                # Update attributes in case they changed (e.g. pinned status, timestamp)
                obj.content = i['content']
                obj.pinned = bool(i['pinned'])
                obj.timestamp = i['timestamp']
                obj.time_str = i['time']
                new_gobjects.append(obj)
            else:
                # Create new object
                new_obj = ClipboardItem(
                    item_id=i['id'],
                    content=i['content'],
                    timestamp=i['timestamp'],
                    pinned=bool(i['pinned']),
                    time_str=i['time']
                )
                new_gobjects.append(new_obj)
        
        # Atomic replace: This is much more efficient than remove_all + append
        # and prevents the UI from flickering to empty.
        self.store.splice(0, self.store.get_n_items(), new_gobjects)
    
    def filter_func(self, item):
        """Logic for the search bar. Returns True if item should be shown."""
        search_text = self.search_entry.get_text().strip().lower()
        if not search_text:
            return True
        return search_text in item.content.lower()

    def on_search_changed(self, entry):
        # Update the filter. This triggers the model to re-evaluate visibility.
        self.filter.changed(Gtk.FilterChange.DIFFERENT)

    def create_row_widget(self, item: ClipboardItem):
        """
        Factory method: Creates the UI row for a specific ClipboardItem.
        This replaces the manual for-loop in the old 'refresh_list'.
        """
        row = Gtk.ListBoxRow()
        # We attach the data object to the row for easy access later
        row.item = item 
        
        if item.pinned:
            row.add_css_class("pinned-item")
        
        main_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        main_box.set_margin_top(8)
        main_box.set_margin_bottom(8)
        main_box.set_margin_start(12)
        main_box.set_margin_end(12)

        content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        content_box.set_hexpand(True)

        time_label = Gtk.Label(label=item.time_str)
        time_label.set_halign(Gtk.Align.START)
        time_label.add_css_class("caption")
        time_label.set_opacity(0.5)
        content_box.append(time_label)

        # Sanitize text
        display_text = item.content[:DISPLAY_TEXT_LIMIT]
        display_text = re.sub(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])', '', display_text) # Strip ANSI
        display_text = "".join(ch for ch in display_text if ch.isprintable() or ch in '\n\t')
        
        # Check if we need to highlight search terms
        search_query = self.search_entry.get_text().strip()
        if search_query:
            markup = self.highlight_text(display_text, search_query)
        else:
            markup = GLib.markup_escape_text(display_text)

        content_label = Gtk.Label()
        content_label.set_markup(markup)
        content_label.set_ellipsize(Pango.EllipsizeMode.END)
        content_label.set_halign(Gtk.Align.START)
        content_label.set_wrap(True)
        content_label.set_lines(3)
        content_box.append(content_label)

        main_box.append(content_box)

        # Action buttons
        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        actions_box.set_valign(Gtk.Align.CENTER)
        
        def create_action_btn(icon, tooltip, callback, arg):
            btn = Gtk.Button(icon_name=icon)
            btn.add_css_class("flat")
            btn.add_css_class("pin-button")
            btn.set_tooltip_text(tooltip)
            btn.connect("clicked", callback, arg)
            actions_box.append(btn)
        
        pin_icon = "pin-symbolic" if not item.pinned else "pin-filled-symbolic"
        create_action_btn(pin_icon, "Pin/Unpin", self.on_pin_clicked, item.item_id)
        create_action_btn("user-trash-symbolic", "Remove", self.on_delete_clicked, item.item_id)

        main_box.append(actions_box)
        row.set_child(main_box)
        return row

    def highlight_text(self, text, query):
        try:
            pattern = re.compile(re.escape(query), re.IGNORECASE)
        except re.error:
             return GLib.markup_escape_text(text)

        last_idx = 0
        result = []
        for match in pattern.finditer(text):
            start, end = match.span()
            result.append(GLib.markup_escape_text(text[last_idx:start]))
            result.append(f"<b>{GLib.markup_escape_text(text[start:end])}</b>")
            last_idx = end
        
        result.append(GLib.markup_escape_text(text[last_idx:]))
        return "".join(result)

    def on_pin_clicked(self, button, item_id):
        # DB op in background
        app = self.get_application()
        app.executor.submit(lambda: [app.db.toggle_pin(item_id), GLib.idle_add(app.reload_data_background)])
        self.show_toast("Item updated")

    def on_delete_clicked(self, button, item_id):
        app = self.get_application()
        app.executor.submit(lambda: [app.db.delete_item(item_id), GLib.idle_add(app.reload_data_background)])
        self.show_toast("Item deleted")

    def on_clear_clicked(self, btn):
        app = self.get_application()
        app.executor.submit(lambda: [app.db.clear_unpinned(), GLib.idle_add(app.reload_data_background)])
        self.show_toast("History cleared")

    def on_row_activated(self, list_box, row):
        if row and hasattr(row, 'item'):
            self.get_application().copy_to_system(row.item.content)
            self.hide()

    def on_active_changed(self, window, pspec):
        if not self.get_property("is-active"):
            self.hide()

    def on_resize_handle_pressed(self, gesture, n_press, x, y):
        self.get_native().get_surface().begin_resize_drag(3, Gdk.BUTTON_PRIMARY, x, y, Gdk.CURRENT_TIME)

if __name__ == "__main__":
    app = QuickClipApp()
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    logger.info("QuickClip Service starting...")
    app.run(sys.argv)
