"""Tiny in-memory stand-in for the Supabase client, shared by the newer tests."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4


class FakeQuery:
    def __init__(self, client, table):
        self.client, self.table = client, table
        self.operation, self.payload = "select", None
        self.filters, self.membership, self.comparisons = [], [], []
        self.single, self.ordering, self.limit_count = False, None, None

    def select(self, *_a, **_k):
        self.operation = "select"
        return self

    def insert(self, payload):
        self.operation, self.payload = "insert", payload
        return self

    def update(self, payload):
        self.operation, self.payload = "update", payload
        return self

    def delete(self):
        self.operation = "delete"
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def in_(self, key, values):
        self.membership.append((key, list(values)))
        return self

    def lte(self, key, value):
        self.comparisons.append((key, "lte", value))
        return self

    def gte(self, key, value):
        self.comparisons.append((key, "gte", value))
        return self

    def order(self, key, desc=False):
        self.ordering = (key, desc)
        return self

    def limit(self, value):
        self.limit_count = value
        return self

    def maybe_single(self):
        self.single = True
        return self

    def _matches(self, row):
        if not all(row.get(k) == v for k, v in self.filters):
            return False
        if not all(row.get(k) in values for k, values in self.membership):
            return False
        for key, op, value in self.comparisons:
            actual = row.get(key)
            if actual is None:
                return False
            if op == "lte" and not str(actual) <= str(value):
                return False
            if op == "gte" and not str(actual) >= str(value):
                return False
        return True

    def execute(self):
        rows = self.client.rows.setdefault(self.table, [])
        if self.operation == "insert":
            values = self.payload if isinstance(self.payload, list) else [self.payload]
            inserted = []
            for value in values:
                row = dict(value)
                row.setdefault("id", str(uuid4()))
                row.setdefault("occurred_at", datetime.now(timezone.utc).isoformat())
                rows.append(row)
                inserted.append(row)
            return SimpleNamespace(data=inserted)
        matched = [row for row in rows if self._matches(row)]
        if self.operation == "update":
            for row in matched:
                row.update(self.payload)
            return SimpleNamespace(data=matched)
        if self.operation == "delete":
            self.client.rows[self.table] = [row for row in rows if row not in matched]
            return SimpleNamespace(data=matched)
        if self.ordering:
            key, desc = self.ordering
            matched.sort(key=lambda row: row.get(key) or "", reverse=desc)
        if self.limit_count is not None:
            matched = matched[: self.limit_count]
        return SimpleNamespace(data=(matched[0] if matched else None) if self.single else matched)


class FakeSupabase:
    def __init__(self, rows=None, emails=None):
        self.rows = rows or {}
        self.emails = emails or {}
        outer = self

        class _Admin:
            def get_user_by_id(self, user_id):
                return SimpleNamespace(user=SimpleNamespace(email=outer.emails.get(user_id)))

        self.auth = SimpleNamespace(admin=_Admin())

    def table(self, name):
        return FakeQuery(self, name)
