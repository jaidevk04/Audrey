"""A small ERPNext (Frappe v16) REST client.

Auth is a token for a dedicated API user (``Authorization: token key:secret``), so every
document Audrey writes shows that user as its owner, and changes made by anyone else
(a clerk, the stores supervisor) can be told apart by ``modified_by``.

Settings come from the environment (``Audrey/.env``):

    ERP_URL         http://localhost:8080
    ERP_API_KEY     from scripts/erp_seed.py
    ERP_API_SECRET  from scripts/erp_seed.py
    ERP_SYNC        0 turns the whole ERP link off
"""

from __future__ import annotations

import html
import json
import os
import re
from typing import Any
from urllib.parse import quote

import httpx


class ErpError(RuntimeError):
    """ERPNext refused a call. ``message`` is ERPNext's own reason, in plain words when it gave one."""

    def __init__(self, status: int, message: str, exc_type: str = ""):
        super().__init__(f"ERPNext {status}: {message}")
        self.status, self.message, self.exc_type = status, message, exc_type


def plain(text: str) -> str:
    """ERPNext writes its messages as HTML ("<strong>220.0</strong> units of <a ...>Item BOLT-M8</a>"): plain words for pages."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split())


def _reason(resp: httpx.Response) -> tuple[str, str]:
    try:
        body = resp.json()
    except ValueError:
        return plain(resp.text)[:300], ""
    msgs = body.get("_server_messages")
    if msgs:
        try:
            first = json.loads(json.loads(msgs)[0])
            return plain(str(first.get("message", first)))[:300], body.get("exc_type", "")
        except (ValueError, IndexError, TypeError, AttributeError):
            pass
    return plain(str(body.get("exception") or body.get("message") or body))[:300], body.get("exc_type", "")


class ErpClient:
    def __init__(self, url: str | None = None, key: str | None = None, secret: str | None = None, timeout: float = 15.0):
        self.url = (url or os.environ.get("ERP_URL", "http://localhost:8080")).rstrip("/")
        key = key if key is not None else os.environ.get("ERP_API_KEY", "")
        secret = secret if secret is not None else os.environ.get("ERP_API_SECRET", "")
        self.configured = bool(key and secret)
        headers = {"Accept": "application/json"}
        if self.configured:
            headers["Authorization"] = f"token {key}:{secret}"
        self.http = httpx.Client(base_url=self.url, headers=headers, timeout=timeout)

    # ------------------------------------------------------------ plumbing
    def _call(self, method: str, path: str, **kw) -> Any:
        resp = self.http.request(method, path, **kw)
        if resp.status_code >= 400:
            msg, exc_type = _reason(resp)
            raise ErpError(resp.status_code, msg, exc_type)
        body = resp.json() if resp.content else {}
        return body.get("data", body.get("message", body))

    def link(self, doctype: str, name: str) -> str:
        """Where a person opens this document in ERPNext's desk."""
        slug = doctype.lower().replace(" ", "-")
        return f"{self.url}/desk/{slug}/{quote(name, safe='')}"   # v16 desk; /app/ redirects here

    def ref(self, doc: dict, what: str = "") -> dict:
        """The short form put on Audrey's ``erp`` events: enough for a page to show and link it."""
        return {"doctype": doc["doctype"], "name": doc["name"], "url": self.link(doc["doctype"], doc["name"]),
                "what": what, "docstatus": doc.get("docstatus", 0)}

    # ------------------------------------------------------------ reads
    def ping(self) -> str | None:
        """The logged-in API user, or None when ERPNext cannot be reached or the key is wrong."""
        try:
            return self._call("GET", "/api/method/frappe.auth.get_logged_user")
        except (httpx.HTTPError, ErpError):
            return None

    def get(self, doctype: str, name: str) -> dict:
        return self._call("GET", f"/api/resource/{doctype}/{name}")

    def exists(self, doctype: str, name: str) -> bool:
        try:
            self.get(doctype, name)
            return True
        except ErpError as err:
            if err.status == 404:
                return False
            raise

    def list(self, doctype: str, filters: list | dict | None = None, fields: list[str] | None = None,
             order_by: str | None = None, limit: int = 20) -> list[dict]:
        params: dict[str, Any] = {"fields": json.dumps(fields or ["name"]), "limit_page_length": limit}
        if filters:
            params["filters"] = json.dumps(filters)
        if order_by:
            params["order_by"] = order_by
        return self._call("GET", f"/api/resource/{doctype}", params=params)

    def first(self, doctype: str, filters: list | dict, fields: list[str] | None = None) -> dict | None:
        rows = self.list(doctype, filters, fields or ["name"], limit=1)
        return rows[0] if rows else None

    def value(self, doctype: str, filters: list | dict, field: str) -> Any:
        row = self.first(doctype, filters, [field])
        return row[field] if row else None

    def method(self, path: str, **params) -> Any:
        """GET a whitelisted method (reads)."""
        return self._call("GET", f"/api/method/{path}", params={k: json.dumps(v) if isinstance(v, (dict, list)) else v
                                                                  for k, v in params.items()})

    def report(self, name: str, filters: dict | None = None) -> dict:
        """Run a query or script report; returns {'columns': [...], 'result': [...]}."""
        return self._call("POST", "/api/method/frappe.desk.query_report.run",
                          json={"report_name": name, "filters": filters or {}, "ignore_prepared_report": 1})

    # ------------------------------------------------------------ writes
    def create(self, doctype: str, doc: dict, submit: bool = False) -> dict:
        """Insert, then submit when asked: inserting with docstatus 1 skips status bookkeeping (a PO stays 'Draft')."""
        out = self._call("POST", f"/api/resource/{doctype}", json=doc)
        return self.submit(doctype, out["name"]) if submit else out

    def update(self, doctype: str, name: str, changes: dict) -> dict:
        return self._call("PUT", f"/api/resource/{doctype}/{name}", json=changes)

    def submit(self, doctype: str, name: str) -> dict:
        doc = self.get(doctype, name)
        return self._call("POST", "/api/method/frappe.client.submit", json={"doc": doc})

    def cancel(self, doctype: str, name: str) -> None:
        self._call("POST", "/api/method/frappe.client.cancel", json={"doctype": doctype, "name": name})

    def delete(self, doctype: str, name: str) -> None:
        self._call("DELETE", f"/api/resource/{doctype}/{name}")

    def post_method(self, path: str, **body) -> Any:
        """POST a whitelisted method (writes)."""
        return self._call("POST", f"/api/method/{path}", json=body)

    def apply_workflow(self, doctype: str, name: str, action: str) -> dict:
        doc = self.get(doctype, name)
        return self.post_method("frappe.model.workflow.apply_workflow", doc=doc, action=action)


def enabled() -> bool:
    return os.environ.get("ERP_SYNC", "1") != "0" and bool(os.environ.get("ERP_API_KEY"))
