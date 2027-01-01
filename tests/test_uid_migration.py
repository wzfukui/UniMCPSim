"""独立历史库上的 UID 迁移、并发初始化与授权完整性回归。"""

import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models import DatabaseManager  # noqa: E402


TABLES = ("tokens", "applications", "environments")


def _upgrade(path):
    db = DatabaseManager(f"sqlite:///{path}")
    db.engine.dispose()


def _snapshot(conn):
    return {table: conn.execute(f"SELECT id, uid FROM {table} ORDER BY id").fetchall()
            for table in TABLES}


def test_interrupted_uid_migration_preserves_valid_rows_and_repairs_indexes(tmp_path):
    """断在补列之后，夹杂空值、重复值、同名错误索引及有效授权。"""
    path = tmp_path / "partial.db"
    with closing(sqlite3.connect(path)) as conn:
        for table in TABLES:
            conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, name TEXT UNIQUE, uid VARCHAR(36))")
            conn.executemany(f"INSERT INTO {table}(name, uid) VALUES (?, ?)",
                             [(str(i), uid) for i, uid in enumerate(("stable", "stable", None, "", " \t"))])
        conn.executescript("""
            CREATE INDEX ix_tokens_uid ON tokens(uid);
            CREATE UNIQUE INDEX ix_applications_uid ON applications(name);
            CREATE UNIQUE INDEX ix_environments_uid ON environments(uid) WHERE id = 1;
            CREATE INDEX ix_extra ON applications(name);
            CREATE TRIGGER extra_trigger AFTER UPDATE OF name ON applications BEGIN SELECT 1; END;
            ALTER TABLE environments ADD COLUMN version INTEGER;
            UPDATE environments SET version = CASE id WHEN 1 THEN 8 WHEN 2 THEN -5 END;
            ALTER TABLE tokens ADD COLUMN environment_id INTEGER;
            UPDATE tokens SET environment_id = 1 WHERE id = 1;
            CREATE TABLE app_permissions(id INTEGER PRIMARY KEY, token_id INTEGER, application_id INTEGER);
            INSERT INTO app_permissions(token_id, application_id) VALUES (1, 1), (1, 8), (9, 1);
        """)

    _upgrade(path)
    with closing(sqlite3.connect(path)) as conn:
        before = _snapshot(conn)
        for table, rows in before.items():
            assert rows[0] == (1, "stable")
            assert len(rows) == len({uid for _, uid in rows}) == 5
            assert all(uid and len(uid) >= 16 for _, uid in rows[1:])
            assert next(c[3] for c in conn.execute(f"PRAGMA table_info({table})") if c[1] == "uid") == 1
            index = f"ix_{table}_uid"
            entry = next(i for i in conn.execute(f"PRAGMA index_list({table})") if i[1] == index)
            assert entry[2] == 1 and entry[4] == 0
            assert [c[2] for c in conn.execute(f"PRAGMA index_info({index})")] == ["uid"]
            for invalid in (None, "", "  ", "stable"):
                with pytest.raises(sqlite3.IntegrityError):
                    conn.execute(f"UPDATE {table} SET uid = ? WHERE id = 2", (invalid,))
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(f"UPDATE {table} SET name = '0' WHERE id = 2")
        assert conn.execute("SELECT name FROM sqlite_master WHERE name IN ('ix_extra', 'extra_trigger') "
                            "ORDER BY name").fetchall() == [("extra_trigger",), ("ix_extra",)]
        assert conn.execute("SELECT environment_id FROM tokens WHERE id = 1").fetchone() == (1,)
        assert conn.execute("SELECT version FROM environments ORDER BY id").fetchall() == [(8,)] + [(1,)] * 4
        assert conn.execute("SELECT token_id, application_id FROM app_permissions").fetchall() == [(1, 1)]
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    _upgrade(path)
    with closing(sqlite3.connect(path)) as conn:
        assert _snapshot(conn) == before
        for table in ("tokens", "applications"):
            # 直接 SQL 删除和复用 ID，绕过 ORM，也不能继承旧授权。
            conn.execute(f"DELETE FROM {table} WHERE id = 1")
            conn.execute(f"INSERT INTO {table}(id, uid) VALUES (1, 'replacement')")
            assert conn.execute("SELECT count(*) FROM app_permissions").fetchone() == (0,)
            conn.rollback()


def test_concurrent_first_migration(tmp_path):
    """多个实例同时检查未补列的旧库，不产生重复列、不重置另一实例生成的 UID。"""
    path = tmp_path / "concurrent.db"
    with closing(sqlite3.connect(path)) as conn:
        for table in TABLES:
            conn.executescript(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY); INSERT INTO {table} VALUES(1);")
        conn.executescript("CREATE TABLE llm_config(id INTEGER PRIMARY KEY); INSERT INTO llm_config VALUES(1);")

    barrier = Barrier(4)

    def start():
        barrier.wait(timeout=10)
        _upgrade(path)
        with closing(sqlite3.connect(path)) as conn:
            assert conn.execute("SELECT is_active FROM llm_config").fetchone() == (1,)
            for table in TABLES:
                assert next(c[3] for c in conn.execute(f"PRAGMA table_info({table})") if c[1] == "uid") == 1
            return _snapshot(conn)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [f.result() for f in [pool.submit(start) for _ in range(4)]]
    assert all(r == results[0] for r in results)
    assert all(len(rows) == 1 and len(rows[0][1]) >= 16 for rows in results[0].values())


def test_index_name_collision_aborts_entire_migration(tmp_path):
    """索引名在 SQLite 全库共享，不能把别表的同名索引当作迁移成功。"""
    path = tmp_path / "collision.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE environments(id INTEGER PRIMARY KEY);
            CREATE TABLE applications(id INTEGER PRIMARY KEY);
            CREATE INDEX IX_AppLications_UID ON environments(id);
        """)
    with pytest.raises(RuntimeError, match="ix_applications_uid"):
        _upgrade(path)
    with closing(sqlite3.connect(path)) as conn:
        assert [c[1] for c in conn.execute("PRAGMA table_info(environments)")] == ["id"]
        assert conn.execute("PRAGMA table_info(tokens)").fetchall() == []
        assert conn.execute("PRAGMA index_list(environments)").fetchone()[1] == "IX_AppLications_UID"
