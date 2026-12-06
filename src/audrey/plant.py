"""Mock systems of record: MES, CMMS, ERP/stores, EHS and the roster.

Reads are open to everyone. Writes go through :meth:`Plant.write`, which only the
gateway calls, and every write returns a receipt. Swapping this class for real
connectors is the pilot's job; nothing above it should change.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

SEED_PATH = Path(__file__).resolve().parents[2] / "config" / "plant.yaml"

# table -> system of record that owns it
SYSTEMS = {
    "machines": "MES",
    "work_orders": "CMMS",
    "lockout_permits": "EHS",
    "entry_permits": "EHS",
    "goods_receipts": "ERP",
    "discrepancy_notes": "ERP",
    "stock": "Stores",
    "readings": "CMMS",
    "inspection_rounds": "CMMS",
    "warranty_claims": "Warranty portal",
    "service_visits": "Warranty portal",
    "reservations": "Stores",
    "line_stock": "MES",
    "picks": "WMS",
    "orders": "ERP",
    "reviews": "QMS",
    "bikes": "MES",
    "holds": "QMS",
    "bike_readings": "MES",
    "sales_orders": "ERP",
}


def norm(text: str) -> str:
    return " ".join(str(text).lower().replace("_", " ").replace("-", " ").split())


class Plant:
    def __init__(self, seed_path: Path | str = SEED_PATH, now: datetime | None = None):
        seed = yaml.safe_load(Path(seed_path).read_text())
        now = now or datetime.now()
        self.people: dict[str, dict] = seed["people"]
        self.spaces: dict[str, dict] = seed["confined_spaces"]
        self.invoices: dict[str, dict] = {str(k): v for k, v in seed["invoices"].items()}
        self.installed_parts: list[dict] = []
        for p in seed["installed_parts"]:
            installed = now - timedelta(days=p["installed_days_ago"])
            self.installed_parts.append(
                {
                    **p,
                    "installed_on": installed.date().isoformat(),
                    "warranty_ends": (installed + timedelta(days=p["warranty_days"])).date().isoformat(),
                }
            )
        self.tables: dict[str, dict[str, dict]] = {name: {} for name in SYSTEMS}
        self.tables["machines"] = seed["machines"]
        self.tables["stock"] = seed["stock"]
        for rid, r in seed["inspection_rounds"].items():
            self.tables["inspection_rounds"][rid] = {**r, "status": "open", "done": []}
        self.stations: dict[str, dict] = {sid: {"name": s["name"]} for sid, s in seed.get("line_stations", {}).items()}
        for sid, s in seed.get("line_stations", {}).items():
            self.tables["line_stock"][sid] = {"name": s["name"], "items": s["items"]}
        self.tables["orders"] = {str(k): v for k, v in seed.get("orders", {}).items()}
        line = seed.get("bike_line", {})
        self.bike_line: dict = {"name": line.get("name", ""), "stations": line.get("stations", {})}
        self.bike_order: list[str] = list(self.bike_line["stations"])
        for serial, b in line.get("bikes", {}).items():
            self.tables["bikes"][str(serial)] = {"station": b["station"], "done": {k: list(v) for k, v in b.get("done", {}).items()},
                                                 "values": {}, "held": None, "status": "on line"}
        self.repair_history: list[dict] = [
            {**r, "date": (now - timedelta(days=r["days_ago"])).date().isoformat()} for r in seed.get("repair_history", [])
        ]
        self.customers: dict[str, dict] = seed.get("customers", {})
        self.products: dict[str, dict] = seed.get("products", {})
        self.receipts: list[dict] = []
        self._seq: dict[str, int] = {}

    # ------------------------------------------------------------- reads
    def table(self, name: str) -> dict[str, dict]:
        return self.tables[name]

    def get(self, table: str, key: str) -> dict | None:
        return self.tables[table].get(key)

    def find(self, table: str, **where: Any) -> list[dict]:
        return [
            {"id": k, **v}
            for k, v in self.tables[table].items()
            if all(v.get(f) == val for f, val in where.items())
        ]

    def people_with_role(self, role: str) -> list[str]:
        return [pid for pid, p in self.people.items() if p["role"] == role]

    def resolve_machine(self, spoken: str) -> str | None:
        """'Machine 4', 'moulding machine 4', 'pump 7', 'M4' -> machine id."""
        s = norm(spoken)
        for mid, m in self.tables["machines"].items():
            if s in (norm(mid), norm(m["name"])):
                return mid
        digits = "".join(c for c in s if c.isdigit())
        if digits:
            prefix = "P" if "pump" in s else "M" if ("machine" in s or s.startswith("m")) else None
            if prefix and f"{prefix}{digits}" in self.tables["machines"]:
                return f"{prefix}{digits}"
        return None

    def resolve_station(self, spoken: str) -> str | None:
        """'Station 3', 'station three', 'ST-3' -> station id."""
        s = norm(spoken)
        for sid, st in self.stations.items():
            if s in (norm(sid), norm(st["name"])):
                return sid
        digits = "".join(c for c in s if c.isdigit())
        return f"ST-{digits}" if digits and f"ST-{digits}" in self.stations else None

    def bike_at(self, station_id: str) -> str | None:
        hits = [s for s, b in self.tables["bikes"].items() if b["station"] == station_id and b["status"] == "on line"]
        return hits[0] if hits else None

    def resolve_bike_station(self, spoken: str) -> str | None:
        s = norm(spoken)
        for sid, st in self.bike_line["stations"].items():
            if s and s in (norm(sid), norm(st["name"])):
                return sid
        return None

    def resolve_step(self, station_id: str, spoken: str) -> dict | None:
        """'rear cable', 'peeche ka cable', 'torque' -> checklist step. An alias matches when it is in what was said, or
        when all its words are, in any order ("torque anchor bolt" is the step "anchor bolt torque", not "anchor bolt").
        The alias that matches the most words wins, then the longest."""
        s = norm(spoken)
        words = set(s.split())
        best, best_score = None, (0, 0)
        for step in self.bike_line["stations"].get(station_id, {}).get("steps", []):
            for a in [step["id"], step["name"], *step.get("aliases", [])]:
                a = norm(a)
                if not a:
                    continue
                aw = a.split()
                if (a == s or a in s or set(aw) <= words) and (len(aw), len(a)) > best_score:
                    best, best_score = step, (len(aw), len(a))
        return best

    def stock_free(self, item: str) -> int:
        """Stores quantity not already reserved."""
        stock = self.tables["stock"].get(item, {}).get("qty", 0)
        held = sum(r["qty"] for r in self.tables["reservations"].values() if r["item"] == item and r.get("status", "held") == "held")
        return stock - held

    def resolve_item(self, spoken: str) -> str | None:
        s = norm(spoken).removesuffix("s")
        for item in self.tables["stock"]:
            if norm(item) in s or s in norm(item):
                return item
        return None

    def resolve_energy_point(self, machine_id: str, spoken: str) -> dict | None:
        s = norm(spoken)
        points = self.tables["machines"].get(machine_id, {}).get("lockout_list", [])
        for p in points:
            if s in [norm(p["id"]), norm(p["name"]), *map(norm, p.get("aliases", []))]:
                return p
        return None

    def open_lockout_permit(self, machine_id: str) -> dict | None:
        hits = self.find("lockout_permits", machine_id=machine_id, status="open")
        return hits[0] if hits else None

    def open_entry_permit(self, space_id: str) -> dict | None:
        hits = self.find("entry_permits", space_id=space_id, status="open")
        return hits[0] if hits else None

    def open_round_for(self, person_id: str) -> dict | None:
        hits = self.find("inspection_rounds", technician=person_id, status="open")
        return hits[0] if hits else None

    def installed_part(self, machine_id: str, part: str) -> dict | None:
        for p in self.installed_parts:
            a, b = norm(p["part"]), norm(part)
            if p["machine_id"] == machine_id and b and (a in b or b in a):
                return p
        return None

    def resolve_customer(self, spoken: str) -> str | None:
        """'Sharma', 'sharma motors' -> 'Sharma Motors'."""
        s = norm(spoken)
        for name, c in self.customers.items():
            if s and s in [norm(name), *map(norm, c.get("aliases", []))]:
                return name
        return None

    def resolve_product(self, spoken: str) -> str | None:
        """'housing covers', 'covers' -> 'housing cover'."""
        s = norm(spoken)
        for name, p in self.products.items():
            if s and s in [norm(name), *map(norm, p.get("aliases", []))]:
                return name
        return None

    # ------------------------------------------------------------- writes
    def next_id(self, prefix: str, start: int = 1000) -> str:
        self._seq[prefix] = self._seq.get(prefix, start) + 1
        return f"{prefix}-{self._seq[prefix]}"

    def write(self, table: str, key: str, record: dict | None, *, entry_id: str, action: str) -> dict:
        """Create, replace or (record=None) delete one row. Returns the write receipt."""
        before = copy.deepcopy(self.tables[table].get(key))
        if record is None:
            self.tables[table].pop(key, None)
        else:
            self.tables[table][key] = record
        receipt = {
            "receipt_id": f"RCPT-{len(self.receipts) + 1:05d}",
            "system": SYSTEMS[table],
            "table": table,
            "key": key,
            "action": action,
            "entry_id": entry_id,
            "at": datetime.now().isoformat(timespec="seconds"),
            "before": before,
        }
        self.receipts.append(receipt)
        return receipt

    def patch(self, table: str, key: str, changes: dict, *, entry_id: str, action: str) -> dict:
        row = copy.deepcopy(self.tables[table][key])
        row.update(changes)
        return self.write(table, key, row, entry_id=entry_id, action=action)

    def restore(self, receipt: dict, *, entry_id: str) -> dict:
        """Compensating write: put a row back to what it was before `receipt`."""
        return self.write(
            receipt["table"],
            receipt["key"],
            copy.deepcopy(receipt["before"]),
            entry_id=entry_id,
            action=f"undo {receipt['action']}",
        )

    def summary(self) -> dict:
        return {name: copy.deepcopy(rows) for name, rows in self.tables.items()}
