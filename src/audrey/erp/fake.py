"""An in-memory stand-in for ErpClient, for tests that must run without ERPNext.

It keeps documents per doctype, names them like ERPNext does (``PUR-REC-0001``), and
understands the filters the modules use (``=``, ``!=``, ``>``, ``<``, ``in``, ``like``).
It does not run ERPNext's validation: a module's own test against a real ERPNext
(``ERP_TEST=1``) is what proves the documents are accepted.
"""

from __future__ import annotations

import copy
import itertools
from datetime import datetime
from typing import Any

from .client import ErpError

API_USER = "audrey@plant.local"


class FakeErp:
    def __init__(self, user: str = API_USER):
        self.url = "http://erp.test"
        self.user = user
        self.configured = True
        self.docs: dict[str, dict[str, dict]] = {}
        self.calls: list[tuple] = []
        self._n = itertools.count(1)

    # ---------------------------------------------------------- helpers for tests
    def put(self, doctype: str, doc: dict, by: str | None = None) -> dict:
        """Add or change a document as someone else would in ERPNext's desk (``by`` defaults to a clerk)."""
        name = doc.get("name") or self._name(doctype)
        row = {**self.docs.get(doctype, {}).get(name, {}), **doc, "doctype": doctype, "name": name,
               "modified": self._now(), "modified_by": by or "clerk@plant.local"}
        row.setdefault("docstatus", 0)
        self.docs.setdefault(doctype, {})[name] = row
        return copy.deepcopy(row)

    def all(self, doctype: str) -> list[dict]:
        return [copy.deepcopy(d) for d in self.docs.get(doctype, {}).values()]

    def _name(self, doctype: str) -> str:
        prefix = "-".join(w[:3].upper() for w in doctype.split())
        return f"{prefix}-{next(self._n):04d}"

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(sep=" ", timespec="microseconds")

    # ---------------------------------------------------------- ErpClient surface
    def ping(self) -> str:
        return self.user

    def link(self, doctype: str, name: str) -> str:
        return f"{self.url}/desk/{doctype.lower().replace(' ', '-')}/{name}"

    def ref(self, doc: dict, what: str = "") -> dict:
        return {"doctype": doc["doctype"], "name": doc["name"], "url": self.link(doc["doctype"], doc["name"]),
                "what": what, "docstatus": doc.get("docstatus", 0)}

    def get(self, doctype: str, name: str) -> dict:
        try:
            return copy.deepcopy(self.docs[doctype][name])
        except KeyError:
            raise ErpError(404, f"{doctype} {name} not found", "DoesNotExistError") from None

    def exists(self, doctype: str, name: str) -> bool:
        return name in self.docs.get(doctype, {})

    def list(self, doctype: str, filters=None, fields=None, order_by=None, limit: int = 20) -> list[dict]:
        rows = [d for d in self.docs.get(doctype, {}).values() if _match(d, filters)]
        if order_by:
            f, _, direction = order_by.partition(" ")
            rows.sort(key=lambda d: str(d.get(f, "")), reverse=direction.lower() == "desc")
        out = []
        for d in rows[:limit]:
            out.append({k: d.get(k) for k in (fields or ["name"])} if fields != ["*"] else copy.deepcopy(d))
        return out

    def first(self, doctype: str, filters, fields=None) -> dict | None:
        rows = self.list(doctype, filters, fields or ["name"], limit=1)
        return rows[0] if rows else None

    def value(self, doctype: str, filters, field: str) -> Any:
        row = self.first(doctype, filters, [field])
        return row[field] if row else None

    def create(self, doctype: str, doc: dict, submit: bool = False) -> dict:
        self.calls.append(("create", doctype, copy.deepcopy(doc), submit))
        row = self.put(doctype, {**doc, "owner": self.user, **({"docstatus": 1} if submit else {})}, by=self.user)
        return row

    def update(self, doctype: str, name: str, changes: dict) -> dict:
        self.get(doctype, name)
        self.calls.append(("update", doctype, name, copy.deepcopy(changes)))
        return self.put(doctype, {**changes, "name": name}, by=self.user)

    def submit(self, doctype: str, name: str) -> dict:
        self.calls.append(("submit", doctype, name))
        return self.put(doctype, {"name": name, "docstatus": 1}, by=self.user)

    def cancel(self, doctype: str, name: str) -> None:
        self.calls.append(("cancel", doctype, name))
        self.put(doctype, {"name": name, "docstatus": 2}, by=self.user)

    def delete(self, doctype: str, name: str) -> None:
        self.calls.append(("delete", doctype, name))
        self.docs.get(doctype, {}).pop(name, None)

    def apply_workflow(self, doctype: str, name: str, action: str) -> dict:
        self.calls.append(("workflow", doctype, name, action))
        return self.put(doctype, {"name": name, "workflow_state": action}, by=self.user)

    def method(self, path: str, **params) -> Any:
        self.calls.append(("method", path, params))
        return None

    def post_method(self, path: str, **body) -> Any:
        self.calls.append(("post_method", path, body))
        return None

    def report(self, name: str, filters: dict | None = None) -> dict:
        self.calls.append(("report", name, filters))
        return {"columns": [], "result": []}


def _match(d: dict, filters) -> bool:
    if not filters:
        return True
    items = [[k, "=", v] for k, v in filters.items()] if isinstance(filters, dict) else filters
    for f in items:
        field, op, val = (f[-3], f[-2], f[-1])
        v = d.get(field)
        if op == "=" and v != val or op == "!=" and v == val:
            return False
        if op == ">" and not (v is not None and str(v) > str(val)) or op == "<" and not (v is not None and str(v) < str(val)):
            return False
        if op == "in" and v not in val or op == "not in" and v in val:
            return False
        if op == "like" and str(val).strip("%").lower() not in str(v or "").lower():
            return False
    return True
