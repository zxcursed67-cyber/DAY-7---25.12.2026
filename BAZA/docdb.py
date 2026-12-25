from __future__ import annotations
import copy
import json
import os
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

class DatabaseError(Exception):
    pass


class CollectionNotFoundError(DatabaseError):
    pass


class DuplicateIdError(DatabaseError):
    pass


class InvalidDocumentError(DatabaseError):
    pass


class StorageError(DatabaseError):
    pass

class _Missing:
    def __repr__(self) -> str:
        return "<MISSING>"

MISSING = _Missing()

OPERATORS = {
    "$eq": "eq", "=": "eq", "==": "eq",
    "$ne": "ne", "!=": "ne", "<>": "ne",
    "$gt": "gt", ">": "gt",
    "$gte": "gte", ">=": "gte",
    "$lt": "lt", "<": "lt",
    "$lte": "lte", "<=": "lte",
    "$in": "in",
    "$exists": "exists",
}

def get_by_path(doc: Dict[str, Any], path: str) -> Any:
    current: Any = doc
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return MISSING
    return current


def set_by_path(doc: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    current: Any = doc
    for part in parts[:-1]:
        if part not in current:
            current[part] = {}
        if not isinstance(current[part], dict):
            raise InvalidDocumentError(
                f"Нельзя обновить вложенный ключ '{path}': '{part}' не является словарём"
            )
        current = current[part]
    current[parts[-1]] = copy.deepcopy(value)


def _compare(actual: Any, expected: Any, op: str) -> bool:
    if op == "eq":
        try:
            return bool(actual == expected)
        except Exception:
            return False
    if op == "ne":
        return not _compare(actual, expected, "eq")
    if op == "in":
        if not isinstance(expected, (list, tuple, set)):
            raise InvalidDocumentError("Оператор '$in' требует список значений")
        return any(_compare(actual, item, "eq") for item in expected)
    if op == "exists":
        return (actual is not MISSING) == bool(expected)
    if actual is MISSING or actual is None:
        return False
    try:
        if op == "gt":
            return bool(actual > expected)
        if op == "gte":
            return bool(actual >= expected)
        if op == "lt":
            return bool(actual < expected)
        if op == "lte":
            return bool(actual <= expected)
    except TypeError:
        return False
    raise InvalidDocumentError(f"Неизвестный оператор сравнения: {op}")

def _is_operator_spec(value: Any) -> bool:
    return isinstance(value, dict) and any(
        k in OPERATORS or k.startswith("$") for k in value
    )

def matches(doc: Dict[str, Any], query: Dict[str, Any]) -> bool:
    if not isinstance(query, dict):
        raise InvalidDocumentError("Фильтр должен быть словарём")
    for field, expected in query.items():
        actual = get_by_path(doc, field)
        if _is_operator_spec(expected):
            for op_key, op_value in expected.items():
                if op_key not in OPERATORS:
                    raise InvalidDocumentError(f"Неизвестный оператор фильтра: {op_key}")
                if not _compare(actual, op_value, OPERATORS[op_key]):
                    return False
        else:
            if not _compare(actual, expected, "eq"):
                return False
    return True

def _index_key(value: Any) -> Tuple[str, Any]:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return (type(value).__name__, value)
    try:
        return ("json", json.dumps(value, sort_keys=True, ensure_ascii=False))
    except (TypeError, ValueError):
        return ("repr", repr(value))

def validate_query(query: Dict[str, Any]) -> None:
    if not isinstance(query, dict):
        raise InvalidDocumentError("Фильтр должен быть словарём")
    for field, expected in query.items():
        if not isinstance(field, str) or not field:
            raise InvalidDocumentError("Ключ фильтра должен быть непустой строкой")
        if _is_operator_spec(expected):
            for op_key in expected:
                if op_key not in OPERATORS:
                    raise InvalidDocumentError(f"Неизвестный оператор фильтра: {op_key}")


def _condition_is_equality(expected: Any) -> Optional[Any]:
    if _is_operator_spec(expected):
        if set(expected) == {"$eq"}:
            return expected["$eq"]
        if set(expected) == {"="}:
            return expected["="]
        if set(expected) == {"=="}:
            return expected["=="]
        return None
    return expected


class Collection:

    def __init__(self, name: str, index_field: Optional[str] = None) -> None:
        self.name = name
        self.documents: Dict[str, Dict[str, Any]] = {}
        self.index_field: Optional[str] = index_field
        self.index: Dict[Tuple[str, Any], List[str]] = {}

    def rebuild_index(self) -> None:
        self.index.clear()
        if self.index_field is None:
            return
        for doc_id, doc in self.documents.items():
            value = get_by_path(doc, self.index_field)
            if value is not MISSING:
                self.index.setdefault(_index_key(value), []).append(doc_id)

    def _index_add(self, doc_id: str, doc: Dict[str, Any]) -> None:
        if self.index_field is None:
            return
        value = get_by_path(doc, self.index_field)
        if value is not MISSING:
            self.index.setdefault(_index_key(value), []).append(doc_id)

    def _index_remove(self, doc_id: str, doc: Dict[str, Any]) -> None:
        if self.index_field is None:
            return
        value = get_by_path(doc, self.index_field)
        if value is not MISSING:
            key = _index_key(value)
            ids = self.index.get(key)
            if ids is not None and doc_id in ids:
                ids.remove(doc_id)
                if not ids:
                    del self.index[key]

    def set_index(self, field: Optional[str]) -> None:
        if field is not None and not isinstance(field, str):
            raise InvalidDocumentError("Имя индексируемого поля должно быть строкой")
        self.index_field = field
        self.rebuild_index()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index_field": self.index_field,
            "documents": list(self.documents.values()),
        }

    @classmethod
    def from_dict(cls, name: str, data: Dict[str, Any]) -> "Collection":
        if not isinstance(data, dict) or not isinstance(data.get("documents", []), list):
            raise StorageError(f"Некорректная структура коллекции '{name}'")
        coll = cls(name, data.get("index_field"))
        for doc in data["documents"]:
            if not isinstance(doc, dict) or "_id" not in doc:
                raise StorageError(f"Некорректный документ в коллекции '{name}'")
            doc_id = str(doc["_id"])
            if doc_id in coll.documents:
                raise StorageError(f"Дублирующийся _id '{doc_id}' в коллекции '{name}'")
            coll.documents[doc_id] = doc
        coll.rebuild_index()
        return coll

class Database:

    def __init__(self, name: str, path: str) -> None:
        self.name = name
        self.path = os.path.abspath(path)
        self.collections: Dict[str, Collection] = {}
        self.next_id = 1
        self.created_at = datetime.now(timezone.utc).isoformat()

    @classmethod
    def connect(cls, path: str) -> "Database":
        if not isinstance(path, str) or not path.strip():
            raise InvalidDocumentError("Путь к файлу БД должен быть непустой строкой")
        abs_path = os.path.abspath(path)
        db = cls(os.path.splitext(os.path.basename(abs_path))[0], abs_path)

        if not os.path.exists(abs_path):
            parent = os.path.dirname(abs_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            db.save()
            return db

        try:
            with open(abs_path, "r", encoding="utf-8") as fh:
                raw = fh.read()
        except OSError as exc:
            raise StorageError(f"Не удалось прочитать файл БД '{abs_path}': {exc}") from exc

        if not raw.strip():
            raise StorageError(f"Файл БД '{abs_path}' пуст и не содержит корректных данных")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise StorageError(f"Файл БД '{abs_path}' повреждён (неверный JSON): {exc}") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("collections"), dict):
            raise StorageError(f"Некорректный формат файла БД '{abs_path}'")

        db.name = payload.get("name", db.name)
        db.created_at = payload.get("created_at", db.created_at)
        db.next_id = int(payload.get("next_id", 1))
        for coll_name, coll_data in payload["collections"].items():
            db.collections[coll_name] = Collection.from_dict(coll_name, coll_data)
        return db

    def save(self) -> None:
        payload = {
            "format": "docdb.v1",
            "name": self.name,
            "created_at": self.created_at,
            "next_id": self.next_id,
            "collections": {
                name: coll.to_dict() for name, coll in self.collections.items()
            },
        }
        tmp_path = self.path + ".tmp"
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except OSError as exc:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise StorageError(f"Не удалось сохранить БД '{self.path}': {exc}") from exc

    def close(self) -> None:
        self.save()

    def _require_collection(self, name: str) -> Collection:
        if not isinstance(name, str) or name not in self.collections:
            raise CollectionNotFoundError(f"Коллекция '{name}' не существует")
        return self.collections[name]

                            

    def create_collection(self, name: str, index_field: Optional[str] = None) -> Collection:
        if not isinstance(name, str) or not name.strip():
            raise InvalidDocumentError("Имя коллекции должно быть непустой строкой")
        if name in self.collections:
            raise DatabaseError(f"Коллекция '{name}' уже существует")
        coll = Collection(name, index_field)
        self.collections[name] = coll
        return coll

    def drop_collection(self, name: str) -> bool:
        self._require_collection(name)
        del self.collections[name]
        return True

    def list_collections(self) -> List[str]:
        return list(self.collections)

    def create_index(self, collection: str, field: str) -> None:
        self._require_collection(collection).set_index(field)

    def drop_index(self, collection: str) -> None:
        self._require_collection(collection).set_index(None)

    def get_index(self, collection: str) -> Dict[Tuple[str, Any], List[str]]:
        return dict(self._require_collection(collection).index)

                             

    def _generate_id(self, coll: Collection) -> str:
        while True:
            candidate = f"doc_{self.next_id:06d}"
            self.next_id += 1
            if candidate not in coll.documents:
                return candidate

    @staticmethod
    def _normalize_document(document: Any, coll: Collection, allow_existing_id: bool) -> Dict[str, Any]:
        if not isinstance(document, dict):
            raise InvalidDocumentError("Документ должен быть словарём")
        doc = copy.deepcopy(document)
        if "_id" in doc and doc["_id"] is not None:
            doc_id = doc["_id"]
            if not isinstance(doc_id, (str, int)) or isinstance(doc_id, bool):
                raise InvalidDocumentError("_id должен быть строкой или целым числом")
            doc_id = str(doc_id)
            if not doc_id:
                raise InvalidDocumentError("_id не может быть пустым")
            if not allow_existing_id and doc_id in coll.documents:
                raise DuplicateIdError(f"Документ с _id '{doc_id}' уже существует в '{coll.name}'")
            doc["_id"] = doc_id
            return doc
        return doc

    def insert_one(self, collection: str, document: Dict[str, Any]) -> str:
        coll = self._require_collection(collection)
        doc = self._normalize_document(document, coll, allow_existing_id=False)
        doc_id = str(doc.get("_id")) if "_id" in doc else self._generate_id(coll)
        doc["_id"] = doc_id
        coll.documents[doc_id] = doc
        coll._index_add(doc_id, doc)
        return doc_id

    def insert_many(self, collection: str, documents_list: Iterable[Dict[str, Any]]) -> List[str]:
        coll = self._require_collection(collection)
        if not isinstance(documents_list, (list, tuple)):
            raise InvalidDocumentError("Ожидается список документов")
        prepared: List[Dict[str, Any]] = []
        seen_ids = set()
        for document in documents_list:
            doc = self._normalize_document(document, coll, allow_existing_id=False)
            candidate_id = str(doc["_id"]) if "_id" in doc else None
            if candidate_id is not None:
                if candidate_id in seen_ids:
                    raise DuplicateIdError(f"Дублирующийся _id '{candidate_id}' в пакете вставки")
                seen_ids.add(candidate_id)
            prepared.append(doc)

        ids: List[str] = []
        for doc in prepared:
            doc_id = str(doc["_id"]) if "_id" in doc else self._generate_id(coll)
            doc["_id"] = doc_id
            coll.documents[doc_id] = doc
            coll._index_add(doc_id, doc)
            ids.append(doc_id)
        return ids

                                 

    def get_by_id(self, collection: str, doc_id: str) -> Optional[Dict[str, Any]]:
        coll = self._require_collection(collection)
        doc = coll.documents.get(str(doc_id))
        return copy.deepcopy(doc) if doc is not None else None

    def count(self, collection: str, query: Optional[Dict[str, Any]] = None) -> int:
        return len(self.find(collection, query or {}))

    def _candidate_ids(self, coll: Collection, query: Dict[str, Any]) -> Optional[List[str]]:
        if coll.index_field is None or coll.index_field not in query:
            return None
        eq_value = _condition_is_equality(query[coll.index_field])
        if eq_value is None:
            return None
        return list(coll.index.get(_index_key(eq_value), []))

    def find(self, collection: str, query_dict: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        coll = self._require_collection(collection)
        query = query_dict or {}
        validate_query(query)
        candidates = self._candidate_ids(coll, query)
        iterable = (
            ((doc_id, coll.documents[doc_id]) for doc_id in candidates)
            if candidates is not None
            else coll.documents.items()
        )
        return [copy.deepcopy(doc) for _id, doc in iterable if matches(doc, query)]

    def find_one(self, collection: str, query_dict: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        results = self.find(collection, query_dict)
        return results[0] if results else None

    def update(
        self,
        collection: str,
        query_dict: Dict[str, Any],
        update_dict: Dict[str, Any],
    ) -> int:
        coll = self._require_collection(collection)
        validate_query(query_dict or {})
        if not isinstance(update_dict, dict) or not update_dict:
            raise InvalidDocumentError("update_dict должен быть непустым словарём")
        if any(k.startswith("_id") for k in update_dict):
            raise InvalidDocumentError("Запрещено изменять поле _id")
        updates = update_dict.get("$set", update_dict)
        if not isinstance(updates, dict) or not updates:
            raise InvalidDocumentError("$set должен быть непустым словарём")
        if any(k.startswith("_id") for k in updates):
            raise InvalidDocumentError("Запрещено изменять поле _id")

        candidates = self._candidate_ids(coll, query_dict or {})
        iterable = (
            [(doc_id, coll.documents[doc_id]) for doc_id in candidates]
            if candidates is not None
            else list(coll.documents.items())
        )
        changed = 0
        for doc_id, doc in iterable:
            if not matches(doc, query_dict or {}):
                continue
            if coll.index_field is not None:
                coll._index_remove(doc_id, doc)
            for key, value in updates.items():
                set_by_path(doc, key, value)
            if coll.index_field is not None:
                coll._index_add(doc_id, doc)
            changed += 1
        return changed

    def delete(self, collection: str, query_dict: Dict[str, Any]) -> int:
        coll = self._require_collection(collection)
        validate_query(query_dict or {})
        candidates = self._candidate_ids(coll, query_dict or {})
        iterable = (
            [(doc_id, coll.documents[doc_id]) for doc_id in candidates]
            if candidates is not None
            else list(coll.documents.items())
        )
        to_delete = [doc_id for doc_id, doc in iterable if matches(doc, query_dict or {})]
        for doc_id in to_delete:
            coll._index_remove(doc_id, coll.documents[doc_id])
            del coll.documents[doc_id]
        return len(to_delete)

    def __repr__(self) -> str:
        return (
            f"Database(name={self.name!r}, path={self.path!r}, "
            f"collections={list(self.collections)})"
        )


def connect(path: str) -> Database:
    return Database.connect(path)
