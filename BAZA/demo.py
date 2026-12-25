import json
import os
import shutil

from docdb import (
    CollectionNotFoundError,
    DatabaseError,
    DuplicateIdError,
    InvalidDocumentError,
    StorageError,
    connect,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "demo_data")
DB_PATH = os.path.join(DATA_DIR, "university.json")

NAMES = [
    "Анна", "Иван", "Мария", "Дмитрий", "Елена", "Сергей", "Ольга", "Алексей",
    "Наталья", "Артём", "Ирина", "Максим", "Екатерина", "Никита", "Дарья",
    "Павел", "Алина", "Роман", "Виктория", "Егор", "Ксения", "Андрей",
    "Валерия", "Кирилл", "София",
]
GROUPS = ["ИС-21", "ИС-22", "ПИ-21"]
CITIES = ["Москва", "Казань", "Новосибирск", "Тюмень"]
COURSES = [
    ("Математический анализ", 6), ("Программирование на Python", 5),
    ("Структуры данных", 4), ("Базы данных", 5), ("Алгоритмы", 5),
    ("Операционные системы", 4), ("Компьютерные сети", 4),
    ("Веб-разработка", 3), ("Тестирование ПО", 3), ("Анализ данных", 4),
    ("Машинное обучение", 5), ("Английский язык", 3),
]


def section(title):
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def show_docs(label, docs, limit=4):
    print(f"{label}: найдено {len(docs)}")
    for doc in docs[:limit]:
        print("  ", json.dumps(doc, ensure_ascii=False))


def demo_error(label, func):
    try:
        func()
    except DatabaseError as exc:
        print(f"  [корректно перехвачено] {label}: {type(exc).__name__}: {exc}")
    else:
        raise AssertionError(f"Ожидалась ошибка: {label}")


def main():
    if os.path.exists(DATA_DIR):
        shutil.rmtree(DATA_DIR)
    os.makedirs(DATA_DIR, exist_ok=True)

             
    section("СЕАНС 1: создание БД, наполнение, CRUD, индекс и атомарная запись")

    db = connect(DB_PATH)
    print(f"Открыта БД: {db} (файл создан: {os.path.exists(DB_PATH)})")

    db.create_collection("students", index_field="group")
    db.create_collection("courses")
    db.create_collection("_temporary")
    db.drop_collection("_temporary")
    print("Коллекции:", db.list_collections())

    students = [
        {
            "name": name,
            "age": 18 + (i % 7),
            "group": GROUPS[i % 3],
            "grades": {
                "math": 3 + (i % 3),
                "cs": 3 + ((i + 1) % 3),
                "db": 3 + ((i + 2) % 3),
            },
            "address": {"city": CITIES[i % 4]},
            "active": i % 5 != 0,
        }
        for i, name in enumerate(NAMES)
    ]
    student_ids = db.insert_many("students", students)
    print(f"insert_many('students'): добавлено {len(student_ids)} документов, "
          f"первый _id = {student_ids[0]}, последний = {student_ids[-1]}")

    courses = [
        {"_id": f"course_{i + 1:02d}", "title": title, "credits": credits,
         "department": "ИТ" if credits >= 4 else "Общий"}
        for i, (title, credits) in enumerate(COURSES)
    ]
    course_ids = db.insert_many("courses", courses)
    print(f"insert_many('courses'): добавлено {len(course_ids)} документов "
          f"(все _id заданы пользователем, например {course_ids[0]})")

    extra_id = db.insert_one("courses", {
        "title": "Практикум по СУБД", "credits": 3, "department": "ИТ"
    })
    print(f"insert_one('courses'): сгенерирован _id = {extra_id}")

    total = sum(db.count(c) for c in db.list_collections())
    print(f"Итого документов в БД: {total} (студентов: {db.count('students')}, "
          f"курсов: {db.count('courses')})")
    assert total >= 30

    section("Поиск и фильтрация (вложенные ключи, операторы, индекс)")
    index = db.get_index("students")
    print("Индекс students по полю 'group':",
          {str(k): v for k, v in index.items()})
    assert db.count("students", {"group": "ИС-21"}) == len(index[("str", "ИС-21")])

    show_docs("find: точное совпадение через индекс {'group': 'ИС-21'}",
              db.find("students", {"group": "ИС-21"}))
    show_docs("find: вложенный ключ {'grades.math': 5}",
              db.find("students", {"grades.math": 5}))
    show_docs("find: интервал {'age': {'>': 20, '<': 23}}",
              db.find("students", {"age": {">": 20, "<": 23}}))
    show_docs("find: неравенство {'address.city': {'$ne': 'Москва'}, 'active': True}",
              db.find("students", {"address.city": {"$ne": "Москва"}, "active": True}))
    show_docs("find_one: {'_id': 'course_04'}",
              [db.find_one("courses", {"_id": "course_04"})])

    assert db.count("students", {"group": "ИС-21"}) == 9
    assert db.count("students", {"grades.math": 5}) == 8

    section("Частичное обновление и удаление")
    before = db.get_by_id("students", "doc_000002")
    updated = db.update("students", {"name": "Иван"},
                        {"grades.math": 5, "address.city": "Тюмень", "active": False})
    after = db.get_by_id("students", "doc_000002")
    print(f"update: обновлено {updated} документов")
    print("  до: ", json.dumps(before, ensure_ascii=False))
    print("  после:", json.dumps(after, ensure_ascii=False))
    assert updated == 1
    assert before["age"] == after["age"] and before["grades"]["cs"] == after["grades"]["cs"]
    assert after["grades"]["math"] == 5 and after["address"]["city"] == "Тюмень"

    removed = db.delete("students", {"age": {"$lt": 19}})
    print(f"delete: удалено {removed} документов с age < 19")
    print(f"Осталось студентов: {db.count('students')}")
    assert removed == 4 and db.count("students") == 21

    section("Обработка ошибок")
    demo_error("несуществующая коллекция", lambda: db.find("no_such_collection", {}))
    demo_error("дубликат _id", lambda: db.insert_one("students", {"_id": "doc_000002"}))
    demo_error("документ не словарь", lambda: db.insert_one("students", ["bad"]))
    demo_error("неизвестный оператор", lambda: db.find("students", {"age": {"$wrong": 1}}))

    empty_path = os.path.join(DATA_DIR, "empty.json")
    with open(empty_path, "w", encoding="utf-8"):
        pass
    demo_error("пустой файл БД", lambda: connect(empty_path))
    os.remove(empty_path)

    section("Атомарная запись на диск (save: *.tmp -> os.replace)")
    db.save()
    print(f"Основной файл: {DB_PATH} ({os.path.getsize(DB_PATH)} байт)")
    print(f"Временный файл db.tmp остался? {os.path.exists(DB_PATH + '.tmp')}")
    assert not os.path.exists(DB_PATH + ".tmp")
    with open(DB_PATH, "r", encoding="utf-8") as fh:
        disk_state = json.load(fh)
    print("В файле записано коллекций:", list(disk_state["collections"]),
          "next_id =", disk_state["next_id"])
    db.close()

             
    section("СЕАНС 2: повторное открытие БД из нового сеанса")
    db2 = connect(DB_PATH)
    print("Загружено коллекций:", db2.list_collections())
    print("Студентов:", db2.count("students"), "курсов:", db2.count("courses"))
    print("Индекс восстановлен из документации и перестроен:",
          db2.get_index("students").get(("str", "ИС-21")))
    restored = db2.get_by_id("students", "doc_000001")
    print("Удалённый документ doc_000001 (был age=18):", restored)
    updated_doc = db2.get_by_id("students", "doc_000002")
    print("Обновлённый документ doc_000002 после перезапуска:",
          json.dumps(updated_doc, ensure_ascii=False))

    assert db2.count("students") == 21
    assert db2.count("courses") == 13
    assert db2.count("students", {"age": {"$lt": 19}}) == 0
    assert updated_doc["grades"]["math"] == 5
    assert updated_doc["address"]["city"] == "Тюмень"
    assert updated_doc["active"] is False
    assert db2.get_index("students").get(("str", "ИС-21")) is not None
    db2.close()

    section("ДЕМОНСТРАЦИЯ ЗАВЕРШЕНА: все проверки сохранности пройдены")


if __name__ == "__main__":
    main()
