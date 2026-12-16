"""Optional local SQLite log of raw register reads, for diagnostics and reverse engineering."""

from __future__ import annotations

import json
import sqlite3
import time


class NullStore:
    def add(self, battery: str, regs: list[int]) -> None:
        pass

    def prune(self) -> None:
        pass

    def close(self) -> None:
        pass


class Store:
    def __init__(self, path: str, retention_days: int) -> None:
        self._db = sqlite3.connect(path)
        self._retention = retention_days * 86400
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS readings(ts INTEGER NOT NULL, battery TEXT NOT NULL, "
            "regs TEXT NOT NULL)"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS readings_ts ON readings(ts)")
        self._db.commit()

    def add(self, battery: str, regs: list[int]) -> None:
        self._db.execute(
            "INSERT INTO readings VALUES (?, ?, ?)", (int(time.time()), battery, json.dumps(regs))
        )
        self._db.commit()

    def prune(self) -> None:
        self._db.execute("DELETE FROM readings WHERE ts < ?", (int(time.time()) - self._retention,))
        self._db.commit()

    def close(self) -> None:
        self._db.close()


def open_store(path: str | None, retention_days: int) -> Store | NullStore:
    return Store(path, retention_days) if path else NullStore()
