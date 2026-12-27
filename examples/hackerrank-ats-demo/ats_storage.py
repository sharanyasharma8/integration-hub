"""SQLite-backed local ATS state for the HackerRank integration demo.

The mock receiver is not a production ATS. This store makes its synthetic
candidate records and processed event IDs survive local receiver restarts.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


class SQLiteATSStore:
    """Persist candidate snapshots and processed event IDs in a local SQLite DB."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(Path(path).expanduser())
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS candidate_records (
                    candidate_key TEXT PRIMARY KEY,
                    record_json TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS processed_events (
                    event_id TEXT PRIMARY KEY
                )
                """
            )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def load_candidates(self) -> dict[str, dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT candidate_key, record_json FROM candidate_records"
            ).fetchall()
        return {key: json.loads(record) for key, record in rows}

    def save_candidate(self, key: str, record: dict[str, Any]) -> None:
        serialized = json.dumps(record, sort_keys=True, allow_nan=False)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO candidate_records (candidate_key, record_json)
                VALUES (?, ?)
                ON CONFLICT(candidate_key)
                DO UPDATE SET record_json = excluded.record_json
                """,
                (key, serialized),
            )

    def delete_candidate(self, key: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM candidate_records WHERE candidate_key = ?", (key,)
            )

    def clear_candidates(self) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM candidate_records")

    def load_event_ids(self) -> set[str]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT event_id FROM processed_events"
            ).fetchall()
        return {row[0] for row in rows}

    def add_event_id(self, event_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO processed_events (event_id) VALUES (?)",
                (event_id,),
            )

    def discard_event_id(self, event_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM processed_events WHERE event_id = ?", (event_id,)
            )

    def clear_event_ids(self) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM processed_events")


class PersistentCandidateRecords(dict[str, dict[str, Any]]):
    """Dictionary-compatible candidate records backed by SQLite."""

    def __init__(self, store: SQLiteATSStore) -> None:
        self._store = store
        dict.__init__(self, store.load_candidates())

    def __setitem__(self, key: str, record: dict[str, Any]) -> None:
        self._store.save_candidate(key, record)
        dict.__setitem__(self, key, record)

    def __delitem__(self, key: str) -> None:
        if key not in self:
            raise KeyError(key)
        self._store.delete_candidate(key)
        dict.__delitem__(self, key)

    def clear(self) -> None:
        self._store.clear_candidates()
        dict.clear(self)

    def update(self, *args: Any, **kwargs: Any) -> None:
        values = dict(*args, **kwargs)
        for key, value in values.items():
            self[key] = value

    def setdefault(self, key: str, default: Any = None) -> dict[str, Any]:
        if key not in self:
            self[key] = default
        return self[key]

    def pop(self, key: str, *default: Any) -> dict[str, Any]:
        if key not in self:
            if default:
                return default[0]
            raise KeyError(key)
        value = self[key]
        del self[key]
        return value


class PersistentEventIDs(set[str]):
    """Set-compatible event IDs backed by SQLite."""

    def __init__(self, store: SQLiteATSStore) -> None:
        self._store = store
        set.__init__(self, store.load_event_ids())

    def add(self, event_id: str) -> None:
        self._store.add_event_id(event_id)
        set.add(self, event_id)

    def discard(self, event_id: str) -> None:
        self._store.discard_event_id(event_id)
        set.discard(self, event_id)

    def clear(self) -> None:
        self._store.clear_event_ids()
        set.clear(self)
