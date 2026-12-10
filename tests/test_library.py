"""Tests for Up next / History (library.py).  Run: python3 -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from xyzprint import library  # noqa: E402


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._saved = (library.FILE, library.IMPORTS, library.TRASH)
        library.FILE = os.path.join(self.tmp, "library.json")
        library.IMPORTS = os.path.join(self.tmp, "imports")
        library.TRASH = os.path.join(self.tmp, "Trash")
        self.folder = os.path.join(self.tmp, "print")
        os.makedirs(library.IMPORTS)
        os.makedirs(self.folder)
        self.a, self.b = os.path.join(self.folder, "a.stl"), os.path.join(self.folder, "b.stl")
        self.imp = os.path.join(library.IMPORTS, "c.stl")
        for p in (self.a, self.b, self.imp):
            open(p, "w").write("solid x\n")
        self.files = [{"path": p, "name": os.path.basename(p)} for p in (self.a, self.b, self.imp)]

    def tearDown(self):
        library.FILE, library.IMPORTS, library.TRASH = self._saved

    def names(self):
        up, hist = library.split(self.files)
        return [f["name"] for f in up], [f["name"] for f in hist]

    def test_finished_print_moves_to_history_and_back(self):
        library.mark_done(self.a, "printed", "jobs/x")
        self.assertEqual(self.names(), (["b.stl", "c.stl"], ["a.stl"]))
        library.print_again(self.a)
        self.assertEqual(self.names(), (["a.stl", "b.stl", "c.stl"], []))

    def test_delete_keeps_the_users_model_file(self):
        library.mark_done(self.a)
        self.assertFalse(library.delete(self.a))
        self.assertTrue(os.path.exists(self.a))
        self.assertEqual(self.names(), (["b.stl", "c.stl"], []))

    def test_delete_trashes_an_imported_copy(self):
        self.assertTrue(library.delete(self.imp))
        self.assertFalse(os.path.exists(self.imp))
        self.assertTrue(os.path.exists(os.path.join(library.TRASH, "c.stl")))
        self.files = self.files[:2]
        self.assertEqual(self.names(), (["a.stl", "b.stl"], []))

    def test_importing_again_brings_it_back(self):
        library.delete(self.b)
        library.restore(self.b)
        self.assertIn("b.stl", self.names()[0])

    def test_history_is_newest_first_and_survives_a_missing_file(self):
        library.mark_done(self.a)
        d = library.load()
        d["done"][self.a]["at"] = "2026-12-01 10:00"
        library._save(d)
        library.mark_done(self.b)
        os.remove(self.b)
        self.files = [f for f in self.files if f["path"] != self.b]
        up, hist = library.split(self.files)
        self.assertEqual([f["name"] for f in hist], ["b.stl", "a.stl"])
        self.assertTrue(hist[0]["missing"])


if __name__ == "__main__":
    unittest.main()
