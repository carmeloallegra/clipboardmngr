import unittest
import os
import shutil
import tempfile
import time
import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gio

# Import our app components
from quickclip import QuickClipWindow, ClipboardDatabase

class MockApp(Adw.Application):
    """A non-unique application for testing to avoid D-Bus issues"""
    def __init__(self, db_path):
        super().__init__(application_id='com.melo.quickclip.test',
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.db = ClipboardDatabase(db_path)
        self.last_added_text = None
        self.is_incognito = False

    def copy_to_system(self, text):
        self.last_added_text = text

    def reload_data_background(self):
        # Mock this for UI tests
        pass

class TestQuickClipUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Initialize GTK/Adwaita
        try:
            Adw.init()
        except Exception as e:
            raise unittest.SkipTest(f"Could not initialize GTK (headless environment?): {e}")

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "test_ui.db")
        self.app = MockApp(self.db_path)
        # We don't run app.run(), we just use the instance
        self.win = QuickClipWindow(application=self.app)

    def tearDown(self):
        self.win.destroy()
        self.app.db.conn.close()
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir)


    def test_ui_initialization(self):
        """Verify essential UI components exist"""
        self.assertEqual(self.win.get_title(), "QuickClip")
        self.assertIsInstance(self.win.search_entry, Gtk.SearchEntry)
        self.assertIsInstance(self.win.list_box, Gtk.ListBox)

    def test_list_population(self):
        """Verify that DB items appear in the UI list"""
        content1 = f"UI Test Item 1 {time.time()}"
        content2 = f"UI Test Item 2 {time.time()}"
        self.app.db.add_item(content1)
        self.app.db.add_item(content2)
        
        items = self.app.db.get_all_items()
        self.win.update_model(items)
        
        # Check first row (should be the newest)
        row = self.win.list_box.get_row_at_index(0)
        self.assertIsNotNone(row)
        self.assertEqual(row.item.content, content2)
        
        # Check second row
        next_row = self.win.list_box.get_row_at_index(1)
        self.assertIsNotNone(next_row)
        self.assertEqual(next_row.item.content, content1)


    def test_search_filtering_ui(self):
        """Verify that search entry filters the list"""
        self.app.db.add_item("Apple")
        self.app.db.add_item("Banana")
        
        items = self.app.db.get_all_items()
        self.win.update_model(items)
        
        # Manually set search text. The ListModel filter should handle it.
        self.win.search_entry.set_text("App")
        # Trigger filter update
        self.win.on_search_changed(self.win.search_entry)
        
        # Filtered model might take a moment or be immediate
        row = self.win.list_box.get_row_at_index(0)
        self.assertIsNotNone(row)
        self.assertEqual(row.item.content, "Apple")
        
        # Should only have one result visible
        self.assertIsNone(self.win.list_box.get_row_at_index(1))

    def test_empty_state_label(self):
        """Verify that list is empty when DB is empty"""
        # (The new implementation doesn't have a special 'Empty' row by default)
        items = self.app.db.get_all_items()
        # Filter items if we have some from previous tests (since we use same DB in this session)
        # But we'll try to use a fresh DB path for each run.
        self.win.update_model(items)
        
        # If DB was empty, list should have 0 items
        if not items:
            self.assertIsNone(self.win.list_box.get_row_at_index(0))


if __name__ == '__main__':
    unittest.main()
