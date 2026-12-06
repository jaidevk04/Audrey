"""The tools the voice agent may call, and nothing else.

One tool per workflow drafts an entry; a handful of shared tools confirm, correct,
cancel, undo and look things up. No tool writes to a plant system directly: every
one of them goes through the gateway.
"""

from __future__ import annotations

from typing import Any

from .gateway import Entry, Gateway
from .workflows import WORKFLOWS

NEXT = {
    "read_back": "NOT saved yet. Say this read-back to the worker in their own language. If they say yes, call confirm_entry. If they correct anything, call revise_entry with the changed fields.",
    "blocked": "REFUSED by plant rules; nothing was saved. Tell the worker this clearly, in their language. Do not retry with changed values unless the worker gives new information.",
    "pending_approval": "Waiting for a named approver; nothing is saved yet. Tell the worker. You will be told when the approver answers.",
    "committed": "Saved. Tell the worker this result in their language, briefly.",
    "undone": "Reversed. Tell the worker.",
    "cancelled": "Nothing was saved. Tell the worker.",
    "invalid": "Nothing was saved. Ask the worker for what is missing or unclear.",
}

SHARED = [
    {
        "name": "confirm_entry",
        "description": "Save a draft after the worker has heard the read-back and said yes. Never call this before the worker agrees.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {"entry_id": {"type": "string", "description": "ID of the draft, e.g. E-0003."}},
            "required": ["entry_id"],
        },
    },
    {
        "name": "revise_entry",
        "description": "The worker corrected the read-back ('no, 4471'). Creates a new draft with the changed fields.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "entry_id": {"type": "string"},
                "changes": {"type": "object", "description": "Only the fields that change, with their new values."},
            },
            "required": ["entry_id", "changes"],
        },
    },
    {
        "name": "cancel_entry",
        "description": "The worker does not want this draft saved after all.",
        "parameters_json_schema": {"type": "object", "properties": {"entry_id": {"type": "string"}}, "required": ["entry_id"]},
    },
    {
        "name": "undo_last",
        "description": "The worker said 'undo that'. Reverses their most recent saved entry if it is under 60 seconds old.",
        "parameters_json_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_context",
        "description": "Read-only look-up in the plant systems. Use it to answer questions and to fill gaps before drafting.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "enum": ["lockout", "machine", "stock", "invoice", "round", "warranty", "my_entries", "order_delay"],
                    "description": "lockout: list and lock state for a machine. machine: status and open work orders. stock: quantity of an item. invoice: what a supplier invoice says. round: progress of my inspection round. warranty: fitted parts and warranty dates for a machine. my_entries: my open drafts and approvals. order_delay: why a customer's sales order may be late, read live from ERPNext (the order, stock, receipts and purchase orders for the part it needs, downtime and warranty claims on the machine that makes it), each fact with a link.",
                },
                "id": {"type": "string", "description": "Machine, item or invoice number the question is about; for order_delay the customer (e.g. 'Sharma Motors') or Sales Order name. Leave empty for round and my_entries."},
            },
            "required": ["topic"],
        },
    },
]


def _schema(model) -> dict:
    schema = model.model_json_schema()
    schema.pop("title", None)
    for prop in schema.get("properties", {}).values():
        prop.pop("title", None)
    schema.setdefault("properties", {})
    return schema


def declarations() -> list[dict]:
    """Function declarations for the Gemini Live session."""
    drafts = [
        {"name": wf.kind, "description": wf.description + " Returns a read-back; nothing is saved until confirm_entry.",
         "parameters_json_schema": _schema(wf.model)}
        for wf in WORKFLOWS.values()
    ]
    return drafts + SHARED


class Toolbox:
    def __init__(self, gateway: Gateway):
        self.gw = gateway

    def call(self, speaker: str, name: str, args: dict | None = None, call_id: str | None = None) -> dict:
        args = dict(args or {})
        gw = self.gw
        gw.emit("tool_call", speaker=speaker, name=name, args=args)
        if name in WORKFLOWS:
            out: Any = gw.propose(speaker, name, args, idempotency_key=call_id)
        elif name == "confirm_entry":
            out = gw.confirm(speaker, args.get("entry_id", ""))
        elif name == "revise_entry":
            out = gw.revise(speaker, args.get("entry_id", ""), args.get("changes") or {})
        elif name == "cancel_entry":
            out = gw.cancel(speaker, args.get("entry_id", ""))
        elif name == "undo_last":
            out = gw.undo(speaker)
        elif name == "get_context":
            return {"status": "ok", "saved": False, **self._context(speaker, args.get("topic", ""), args.get("id", ""))}
        else:
            out = {"status": "invalid", "say": f"Unknown tool {name}."}
        return self._result(out)

    @staticmethod
    def _result(out: Entry | dict) -> dict:
        if isinstance(out, Entry):
            res = {"entry_id": out.id, "status": out.status, "tier": out.tier, "say": out.say,
                   "saved": out.status == "committed", "safety_stop": out.safety_stop}
            if out.approver_role and out.status in ("read_back", "pending_approval"):
                res["needs_approval_from"] = out.approver_role
        else:
            res = {"saved": False, **out}
        res["next"] = NEXT.get(res["status"], "")
        return res

    def _context(self, speaker: str, topic: str, ref: str) -> dict:
        p = self.gw.plant
        if topic in ("lockout", "machine", "warranty"):
            mid = p.resolve_machine(ref) or p.people[speaker].get("station", "")
            m = p.get("machines", mid)
            if not m:
                return {"say": f"I don't know machine '{ref}'."}
            if topic == "machine":
                wos = p.find("work_orders", machine_id=mid, status="open")
                return {"machine": m["name"], "state": m["status"], "open_work_orders": wos,
                        "say": f"{m['name']} is {m['status']}. " + (" ".join(f"Work order {w['id']} is open: {w['problem']}." for w in wos) or "No work order is open on it.")}
            if topic == "warranty":
                return {"machine": m["name"], "parts": [x for x in p.installed_parts if x["machine_id"] == mid]}
            permit = p.open_lockout_permit(mid)
            names = [x["name"] for x in m.get("lockout_list", [])]
            listed = ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1] if names else "none"
            return {"say": f"{m['name']} has {len(names)} lock points: {listed}. " + (f"{len(permit['locks'])} of {len(names)} are locked." if permit else "No lockout permit is open."),
                    "machine": m["name"], "lockout_list": names,
                    "permit": permit["id"] if permit else None,
                    "locked": list(permit["locks"]) if permit else [],
                    "zero_energy_confirmed": bool(permit and permit["zero_energy"])}
        if topic == "stock":
            hits = {k: v for k, v in p.table("stock").items() if ref.lower() in k or k in ref.lower()}
            return {"stock": hits or "no such item",
                    "say": " ".join(f"{k[0].upper()}{k[1:]}: {v['qty']} {v['unit']} in stores." for k, v in hits.items()) or f"I can't find '{ref}' in stores."}
        if topic == "invoice":
            inv = p.invoices.get("".join(c for c in ref if c.isdigit()))
            return {"invoice": inv or "not found"}
        if topic == "round":
            rnd = p.open_round_for(speaker)
            if not rnd:
                return {"say": "You have no open inspection round."}
            left = [m for m in rnd["machines"] if m not in rnd["done"]]
            return {"round": rnd["name"], "done": len(rnd["done"]), "total": len(rnd["machines"]),
                    "not_done": [p.get("machines", m)["name"] for m in left]}
        if topic == "order_delay":   # the office: read-only, live from ERPNext (audrey/erp/modules/office.py)
            from .erp.modules.office import order_delay
            return order_delay(self.gw, speaker, ref)
        if topic == "my_entries":
            mine = [e for e in self.gw.entries.values() if e.speaker == speaker and e.status in ("read_back", "pending_approval")]
            return {"open": [{"entry_id": e.id, "kind": e.kind, "status": e.status, "fields": e.fields} for e in mine]}
        return {"say": f"Unknown topic '{topic}'."}
