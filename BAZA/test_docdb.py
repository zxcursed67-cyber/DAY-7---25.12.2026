import json
import os
import tempfile
import unittest

from docdb import (
    CollectionNotFoundError,
    DatabaseError,
    DuplicateIdError,
    InvalidDocumentError,
    StorageError,
    connect,
)

class DocumentDbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "test_db.json")
        self.db = connect(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_connect_creates_file_and_empty_db(self):
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(self.db.list_collections(), [])

    def test_insert_one_and_many_generate_unique_ids(self):
        self.db.create_collection("items")
        ids = [self.db.insert_one("items", {"value": i}) for i in range(10)]
        self.assertEqual(len(set(ids)), 10)
        self.assertTrue(all(i.startswith("doc_") for i in ids))
        batch = self.db.insert_many("items", [{"value": 100}, {"value": 101}])
        self.assertEqual(len(set(ids + batch)), 12)
        self.assertEqual(self.db.count("items"), 12)

    def test_custom_id_and_duplicates(self):
        self.db.create_collection("items")
        self.assertEqual(self.db.insert_one("items", {"_id": "abc", "v": 1}), "abc")
        with self.assertRaises(DuplicateIdError):
            self.db.insert_one("items", {"_id": "abc", "v": 2})
        with self.assertRaises(DuplicateIdError):
            self.db.insert_many("items", [{"_id": "x"}, {"_id": "x"}])
        with self.assertRaises(InvalidDocumentError):
            self.db.insert_one("items", {"_id": ["bad"]})

    def test_find_nested_keys_and_operators(self):
        self.db.create_collection("students")
        self.db.insert_many("students", [
            {"name": "Анна", "age": 18, "grades": {"math": 5}, "tags": ["a", "b"]},
            {"name": "Иван", "age": 21, "grades": {"math": 3}, "tags": ["b"]},
            {"name": "Оля", "age": 24, "grades": {"math": 4}, "tags": []},
        ])
        self.assertEqual(len(self.db.find("students", {"grades.math": 5})), 1)
        self.assertEqual(len(self.db.find("students", {"age": {">": 18, "<=": 21}})), 1)
        self.assertEqual(len(self.db.find("students", {"age": {"$gte": 18}})), 3)
        self.assertEqual(len(self.db.find("students", {"age": {"!=": 21}})), 2)
        self.assertEqual(len(self.db.find("students", {"tags.0": "a"})), 1)
        self.assertEqual(len(self.db.find("students", {"age": {"$in": [18, 24]}})), 2)
        self.assertEqual(len(self.db.find("students", {"grades.math": {"$gt": 3}})), 2)

    def test_index_o1_and_consistency_on_mutations(self):
        self.db.create_collection("students", index_field="group")
        self.db.insert_many("students", [
            {"name": "A", "group": "G1", "age": 20},
            {"name": "B", "group": "G1", "age": 22},
            {"name": "C", "group": "G2", "age": 20},
        ])
        self.assertEqual(len(self.db.get_index("students")[("str", "G1")]), 2)
                                                                   
        self.assertEqual(
            self.db.find("students", {"group": "G1", "age": 22}),
            self.db.find("students", {"age": 22}),
        )
                                        
        self.assertEqual(self.db.update("students", {"name": "B"}, {"group": "G2"}), 1)
        self.assertEqual(len(self.db.get_index("students")[("str", "G1")]), 1)
        self.assertEqual(len(self.db.get_index("students")[("str", "G2")]), 2)
                  
        self.assertEqual(self.db.delete("students", {"group": "G2"}), 2)
        self.assertNotIn(("str", "G2"), self.db.get_index("students"))
        self.assertEqual(len(self.db.get_index("students")[("str", "G1")]), 1)
                                   
        self.db.create_index("students", "grades.math")
        self.db.insert_one("students", {"name": "D", "grades": {"math": 5}})
        self.assertEqual(len(self.db.find("students", {"grades.math": 5})), 1)

    def test_update_is_partial_and_nested(self):
        self.db.create_collection("c")
        doc_id = self.db.insert_one("c", {"a": 1, "nested": {"x": 1, "y": 2}})
        self.assertEqual(
            self.db.update("c", {"_id": doc_id}, {"nested.x": 9, "new": True}), 1
        )
        doc = self.db.get_by_id("c", doc_id)
        self.assertEqual(doc, {"_id": doc_id, "a": 1, "nested": {"x": 9, "y": 2}, "new": True})
        with self.assertRaises(InvalidDocumentError):
            self.db.update("c", {}, {"_id": "hack"})

    def test_results_are_copies(self):
        self.db.create_collection("c")
        self.db.insert_one("c", {"a": {"b": 1}})
        found = self.db.find("c")[0]
        found["a"]["b"] = 999
        self.assertEqual(self.db.find("c")[0]["a"]["b"], 1)

    def test_collections_management(self):
        self.db.create_collection("c1")
        self.db.create_collection("c2")
        self.assertEqual(self.db.list_collections(), ["c1", "c2"])
        self.assertTrue(self.db.drop_collection("c1"))
        with self.assertRaises(CollectionNotFoundError):
            self.db.drop_collection("c1")

    def test_save_atomic_and_reopen_persistence(self):
        self.db.create_collection("students", index_field="group")
        self.db.insert_one("students", {"name": "Анна", "group": "ИС-21"})
        self.db.save()
        self.assertFalse(os.path.exists(self.path + ".tmp"))
        with open(self.path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        self.assertEqual(raw["collections"]["students"]["index_field"], "group")

        db2 = connect(self.path)
        self.assertEqual(db2.count("students"), 1)
        self.assertEqual(db2.find("students", {"group": "ИС-21"})[0]["name"], "Анна")
        self.assertIn(("str", "ИС-21"), db2.get_index("students"))

    def test_error_handling(self):
        with self.assertRaises(CollectionNotFoundError):
            self.db.find("missing")
        with self.assertRaises(CollectionNotFoundError):
            self.db.insert_one("missing", {})
        self.db.create_collection("c")
        with self.assertRaises(InvalidDocumentError):
            self.db.insert_one("c", [1, 2, 3])
        with self.assertRaises(InvalidDocumentError):
            self.db.find("c", {"a": {"$unknown": 1}})
        with self.assertRaises(InvalidDocumentError):
            connect("")

        empty = os.path.join(self.tmp.name, "empty.json")
        with open(empty, "w", encoding="utf-8"):
            pass
        with self.assertRaises(StorageError):
            connect(empty)

        broken = os.path.join(self.tmp.name, "broken.json")
        with open(broken, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        with self.assertRaises(StorageError):
            connect(broken)

        self.assertIsInstance(DatabaseError(), Exception)


if __name__ == "__main__":
    unittest.main()
