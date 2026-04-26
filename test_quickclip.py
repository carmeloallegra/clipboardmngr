import unittest
import os
import shutil
import tempfile
import sqlite3
import time
from quickclip import ClipboardDatabase

class TestClipboardDatabase(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "test.db")
        self.db = ClipboardDatabase(self.db_path)

    def tearDown(self):
        self.db.conn.close()
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir)

    def test_init_database(self):
        # Verify tables are created
        cursor = self.db.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='clipboard_history'")
        self.assertIsNotNone(cursor.fetchone())
        
        # Verify columns
        cursor = self.db.conn.execute("PRAGMA table_info(clipboard_history)")
        columns = {row['name'] for row in cursor.fetchall()}
        expected_columns = {'id', 'content', 'timestamp', 'pinned', 'created_at', 'app_name', 'content_type'}
        self.assertTrue(expected_columns.issubset(columns))

    def test_add_item(self):
        content = f"test content {time.time()}"
        item_id = self.db.add_item(content)
        self.assertIsNotNone(item_id)
        
        # Verify item is in DB
        cursor = self.db.conn.execute("SELECT * FROM clipboard_history WHERE id=?", (item_id,))
        row = cursor.fetchone()
        self.assertEqual(row['content'], content)
        self.assertEqual(row['pinned'], 0)

    def test_add_item_deduplication(self):
        content = f"duplicate content {time.time()}"
        id1 = self.db.add_item(content)
        id2 = self.db.add_item(content)
        
        # Should be the same ID (update existing)
        self.assertEqual(id1, id2)

    def test_add_pinned_item_deduplication(self):
        content = f"pinned duplicate {time.time()}"
        id1 = self.db.add_item(content)
        self.db.toggle_pin(id1)
        
        id2 = self.db.add_item(content)
        
        # Should be the same ID
        self.assertEqual(id1, id2)
        
        # Should remain pinned
        row = self.db.conn.execute("SELECT pinned FROM clipboard_history WHERE id=?", (id1,)).fetchone()
        self.assertEqual(row['pinned'], 1)

    def test_get_all_items(self):
        content = f"item {time.time()}"
        self.db.add_item(content)
        
        items = self.db.get_all_items()
        self.assertTrue(any(i['content'] == content for i in items))


    def test_toggle_pin(self):
        item_id = self.db.add_item("to be pinned")
        
        self.db.toggle_pin(item_id)
        row = self.db.conn.execute("SELECT pinned FROM clipboard_history WHERE id=?", (item_id,)).fetchone()
        self.assertEqual(row['pinned'], 1)
        
        self.db.toggle_pin(item_id)
        row = self.db.conn.execute("SELECT pinned FROM clipboard_history WHERE id=?", (item_id,)).fetchone()
        self.assertEqual(row['pinned'], 0)

    def test_clear_unpinned(self):
        id1 = self.db.add_item("unpinned 1")
        id2 = self.db.add_item("unpinned 2")
        id_pinned = self.db.add_item("pinned")
        self.db.toggle_pin(id_pinned)
        
        self.db.clear_unpinned()
        
        rows = self.db.conn.execute("SELECT id FROM clipboard_history").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['id'], id_pinned)

    def test_delete_item(self):
        item_id = self.db.add_item("to delete")
        self.db.delete_item(item_id)
        
        row = self.db.conn.execute("SELECT * FROM clipboard_history WHERE id=?", (item_id,)).fetchone()
        self.assertIsNone(row)

if __name__ == '__main__':
    unittest.main()
