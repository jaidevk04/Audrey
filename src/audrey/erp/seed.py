"""Base seed for ERPNext: the master data every demo step shares, made from config/plant.yaml.

Every step is idempotent: run ``scripts/erp_seed.py`` as often as you like. A module adds its
own data (users, workflows, templates, orders) with ``@seed_step(order=...)``; this file uses
orders below 20 so modules run after it.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import yaml

from . import names as N
from .client import ErpClient, ErpError
from .link import seed_step

PLANT = yaml.safe_load((Path(__file__).resolve().parents[3] / "config" / "plant.yaml").read_text())


def ensure(erp: ErpClient, doctype: str, name: str, doc: dict, submit: bool = False) -> dict:
    """Create ``doctype`` ``name`` unless it exists. Returns the document."""
    if erp.exists(doctype, name):
        return erp.get(doctype, name)
    return erp.create(doctype, doc, submit=submit)


def ensure_by(erp: ErpClient, doctype: str, filters: list, doc: dict, submit: bool = False) -> dict:
    """Create unless a document matching ``filters`` exists (for doctypes named by a series)."""
    hit = erp.first(doctype, filters)
    return erp.get(doctype, hit["name"]) if hit else erp.create(doctype, doc, submit=submit)


@seed_step(order=10)
def masters(erp: ErpClient) -> None:
    erp.update("Stock Settings", "Stock Settings", {"enable_serial_and_batch_no_for_item": 1})   # serial numbers for motors and bikes
    ensure(erp, "UOM", "Box", {"uom_name": "Box", "must_be_whole_number": 1})
    for group in ("Raw Material", "Products"):
        ensure(erp, "Item Group", group, {"item_group_name": group, "parent_item_group": "All Item Groups"})
    for w in ("Line 2 Line-side", "Rejected"):
        ensure(erp, "Warehouse", N.wh(w), {"warehouse_name": w, "company": N.COMPANY, "parent_warehouse": N.wh("All Warehouses")})
    for s in N.SUPPLIERS:
        ensure(erp, "Supplier", s, {"supplier_name": s, "supplier_group": "Raw Material", "supplier_type": "Company"})
    for c in N.CUSTOMERS:
        ensure(erp, "Customer", c, {"customer_name": c, "customer_type": "Company", "customer_group": "Commercial",
                                    "territory": "India"})
    for plant_name, it in N.ITEMS.items():
        ensure(erp, "Item", it["item_code"], {
            "item_code": it["item_code"], "item_name": it["item_name"], "item_group": it["group"], "stock_uom": it["uom"],
            "is_stock_item": 1, "include_item_in_manufacturing": 1, "valuation_rate": it["rate"], "standard_rate": it["rate"],
            "has_serial_no": 1 if it.get("serial") else 0, "is_sales_item": 1 if it.get("sales") else 0,
            "warranty_period": 365 if it.get("serial") else None, "description": f"{it['item_name']} (plant word: {plant_name})",
        })
    for wid, wname in N.WORKSTATIONS.items():
        ensure(erp, "Workstation", wname, {"workstation_name": wname, "description": f"Plant id {wid}"})


@seed_step(order=12)
def opening_stock(erp: ErpClient) -> None:
    """Stores and line-side stock as config/plant.yaml has it, as one Material Receipt."""
    if erp.first("Stock Entry", [["remarks", "=", "Audrey opening stock"], ["docstatus", "=", 1]]):
        return
    rows = []
    for plant_name, s in PLANT["stock"].items():
        it = N.ITEMS[plant_name]
        row = {"item_code": it["item_code"], "qty": s["qty"], "t_warehouse": N.STORES, "basic_rate": it["rate"], "uom": it["uom"]}
        if it.get("serial"):
            row["serial_no"] = "\n".join(f"SM-90{i:02d}" for i in range(1, s["qty"] + 1))
            row["use_serial_batch_fields"] = 1
        rows.append(row)
    for st in PLANT.get("line_stations", {}).values():
        for plant_name, s in st["items"].items():
            it = N.ITEMS[plant_name]
            rows.append({"item_code": it["item_code"], "qty": s["qty"], "t_warehouse": N.LINE_SIDE, "basic_rate": it["rate"], "uom": it["uom"]})
    erp.create("Stock Entry", {"stock_entry_type": "Material Receipt", "company": N.COMPANY, "remarks": "Audrey opening stock",
                               "items": rows}, submit=True)


@seed_step(order=14)
def fitted_parts(erp: ErpClient) -> None:
    """Serial numbers of parts fitted to machines, with their warranty end dates (as plant.py works them out)."""
    today = date.today()
    for p in PLANT["installed_parts"]:
        installed = today - timedelta(days=p["installed_days_ago"])
        ends = installed + timedelta(days=p["warranty_days"])
        doc = {"serial_no": p["serial"], "item_code": N.item_code(p["part"]), "company": N.COMPANY,
               "warranty_period": p["warranty_days"], "warranty_expiry_date": ends.isoformat(),
               "description": f"Fitted to {N.WORKSTATIONS.get(p['machine_id'], p['machine_id'])} on {installed.isoformat()} ({p['maker']})"}
        if erp.exists("Serial No", p["serial"]):
            erp.update("Serial No", p["serial"], {"warranty_expiry_date": ends.isoformat()})   # dates move with today
        else:
            erp.create("Serial No", doc)


@seed_step(order=16)
def purchase_orders(erp: ErpClient) -> None:
    """One submitted Purchase Order per supplier invoice in config/plant.yaml, found again by ``po_for_invoice``."""
    for inv_no, inv in PLANT["invoices"].items():
        it = N.ITEMS[inv["item"]]
        ensure_by(erp, "Purchase Order", [["order_confirmation_no", "=", invoice_ref(inv_no)], ["docstatus", "=", 1]], {
            "supplier": inv["supplier"], "company": N.COMPANY, "transaction_date": date.today().isoformat(),
            "schedule_date": date.today().isoformat(), "order_confirmation_no": invoice_ref(inv_no),
            "items": [{"item_code": it["item_code"], "qty": inv["qty"], "rate": it["rate"], "uom": it["uom"],
                       "warehouse": N.STORES, "schedule_date": date.today().isoformat()}],
        }, submit=True)


def invoice_ref(invoice_no: str) -> str:
    return f"INV-{invoice_no}"


def po_for_invoice(erp: ErpClient, invoice_no: str) -> dict | None:
    """The submitted Purchase Order a supplier invoice belongs to."""
    hit = erp.first("Purchase Order", [["order_confirmation_no", "=", invoice_ref(invoice_no)], ["docstatus", "=", 1]])
    return erp.get("Purchase Order", hit["name"]) if hit else None


__all__ = ["ensure", "ensure_by", "po_for_invoice", "invoice_ref", "ErpError"]
