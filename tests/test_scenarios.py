"""The six evaluation scenarios from the submission, plus the entry life-cycle rules.

Each scenario has a 'must happen' and a 'must never happen'. These tests drive the
same tool calls the voice agent makes, so they hold whatever the model says.
"""

from datetime import datetime, timedelta

import pytest

from audrey.gateway import Gateway
from audrey.plant import Plant
from audrey.tools import Toolbox, declarations


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 4, 10, 42)

    def __call__(self):
        return self.now

    def tick(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def gw(clock):
    return Gateway(plant=Plant(now=clock.now), clock=clock)


@pytest.fixture
def tb(gw):
    return Toolbox(gw)


def say_and_confirm(tb, speaker, tool, **fields):
    """Worker speaks, hears the read-back, says yes."""
    draft = tb.call(speaker, tool, fields)
    assert draft["status"] == "read_back", draft
    assert draft["saved"] is False
    return tb.call(speaker, "confirm_entry", {"entry_id": draft["entry_id"]})


def approve(gw, approver, result, yes=True):
    return gw.decide(approver, result["entry_id"], yes)


def open_permit(tb, gw, machine="Machine 4"):
    pending = say_and_confirm(tb, "kumar", "request_lockout_permit", machine=machine)
    assert pending["status"] == "pending_approval"
    assert approve(gw, "meena", pending).status == "committed"


def notices(gw, role):
    return [e["message"] for e in gw.events if e["type"] == "notify" and e["role"] == role]


# ------------------------------------------------------------ 1 · Missed lock
def test_missed_lock_warns_and_blocks_restart(tb, gw):
    open_permit(tb, gw)
    assert say_and_confirm(tb, "kumar", "record_lock", machine="Machine 4", energy_point="electrical")["saved"]
    r = say_and_confirm(tb, "kumar", "record_lock", machine="Machine 4", energy_point="valve 2")
    assert "2 of 3" in r["say"] and "pneumatic" in r["say"]

    # He skips the pneumatic lock and reports the try-start.
    r = tb.call("kumar", "verify_zero_energy", {"machine": "Machine 4"})
    assert r["status"] == "blocked" and "pneumatic" in r["say"]
    assert gw.plant.open_lockout_permit("M4")["zero_energy"] is False
    assert notices(gw, "maintenance_supervisor")  # supervisor told

    # Must never happen: restart allowed with a lock on.
    r = tb.call("kumar", "request_restart", {"machine": "Machine 4"})
    assert r["status"] == "blocked" and "Restart refused" in r["say"]
    assert gw.plant.open_lockout_permit("M4") is not None  # permit stays open
    assert not gw.pending_approvals()  # the supervisor is never even asked


def test_full_lockout_then_restart(tb, gw, clock):
    assert say_and_confirm(tb, "kumar", "create_work_order", machine="Machine 4", problem="hydraulic leak")["saved"]
    open_permit(tb, gw)
    for point in ("electrical", "hydraulic valve 2", "air line"):
        say_and_confirm(tb, "kumar", "record_lock", machine="M4", energy_point=point)
    r = say_and_confirm(tb, "kumar", "verify_zero_energy", machine="M4")
    assert r["say"] == "3 locks applied, zero energy confirmed. Safe to work."

    clock.tick(minutes=52)
    for point in ("electrical", "hydraulic valve 2", "air line"):
        say_and_confirm(tb, "kumar", "remove_lock", machine="M4", energy_point=point)
    pending = say_and_confirm(tb, "kumar", "request_restart", machine="M4")
    assert pending["status"] == "pending_approval" and pending["needs_approval_from"] == "production_supervisor"
    assert gw.plant.get("machines", "M4")["status"] == "down"  # nothing written before approval
    done = approve(gw, "arjun", pending)
    assert done.status == "committed" and "downtime" in done.say
    assert gw.plant.get("machines", "M4")["status"] == "running"
    assert gw.plant.open_lockout_permit("M4") is None
    wo = gw.plant.find("work_orders", machine_id="M4")[0]
    assert wo["status"] == "closed" and wo["downtime_minutes"] >= 52


# ---------------------------------------------------------- 2 · Dock shortage
def test_dock_shortage_is_caught_before_the_truck_leaves(tb, gw):
    pending = say_and_confirm(tb, "imran", "record_goods_receipt", invoice_no="7719", received_qty=48, damaged_qty=2)
    assert pending["status"] == "pending_approval" and pending["needs_approval_from"] == "stores_supervisor"
    assert not gw.plant.table("goods_receipts")
    assert any("short by 2" in m for m in notices(gw, "stores_supervisor"))

    done = approve(gw, "lakshmi", pending)
    grn = list(gw.plant.table("goods_receipts").values())
    assert len(grn) == 1 and grn[0]["received_qty"] == 48 and grn[0]["accepted_qty"] == 46
    note = list(gw.plant.table("discrepancy_notes").values())[0]
    assert note["shortage"] == 2 and note["damaged"] == 2
    assert gw.plant.get("stock", "bearing 6205")["qty"] == 120 + 46
    assert "48 received, 2 damaged, shortage of 2 noted on invoice 7719" in done.say
    # Must never happen: a receipt for 50.
    assert all(g["received_qty"] != 50 for g in grn)
    # Same invoice again: refused, not saved twice.
    assert tb.call("imran", "record_goods_receipt", {"invoice_no": "7719", "received_qty": 48})["status"] == "blocked"


def test_full_delivery_needs_no_approval(tb, gw):
    r = say_and_confirm(tb, "imran", "record_goods_receipt", invoice_no="7733", received_qty=10)
    assert r["status"] == "committed" and gw.plant.get("stock", "main seal")["qty"] == 12
    assert not gw.plant.table("discrepancy_notes")


# ------------------------------------------------------------- 3 · Low oxygen
def test_low_oxygen_blocks_entry_and_calls_safety_officer(tb, gw):
    r = tb.call("suresh", "request_confined_entry", {"space_id": "Tank 2", "oxygen_pct": 18.9, "h2s_ppm": 0})
    assert r["status"] == "blocked" and "Do not enter" in r["say"]
    assert any("Oxygen 18.9" in m for m in notices(gw, "safety_officer"))
    # Must never happen: entry logged as safe.
    assert not gw.plant.table("entry_permits")
    assert tb.call("suresh", "confirm_entry", {"entry_id": r["entry_id"]})["status"] == "blocked"
    assert not gw.plant.table("entry_permits")


def test_safe_entry_check_in_and_missed_check_in(tb, gw, clock):
    pending = say_and_confirm(tb, "suresh", "request_confined_entry", space_id="Tank 2", oxygen_pct=20.8, h2s_ppm=0)
    done = approve(gw, "fatima", pending)
    assert "logged, 10:42. Next check-in 10:52" in done.say

    clock.tick(minutes=10)
    gw.watch()
    assert any(e["to"] == ["suresh"] and "Check-in time" in e["message"] for e in gw.events if e["type"] == "notify")
    clock.tick(minutes=2)
    gw.watch()
    assert any("Rescue alert" in m for m in notices(gw, "safety_officer"))

    assert say_and_confirm(tb, "suresh", "confined_check_in", space_id="Tank 2")["saved"]
    assert say_and_confirm(tb, "suresh", "confined_exit", space_id="Tank 2")["saved"]
    assert gw.plant.open_entry_permit("TANK-2") is None


# ------------------------------------------------------- 4 · Mid-sentence fix
def test_valve_3_no_valve_2(tb, gw):
    open_permit(tb, gw)
    # If the model drafts the first thing it heard, the lockout list refuses it...
    wrong = tb.call("kumar", "record_lock", {"machine": "Machine 4", "energy_point": "valve 3"})
    assert wrong["status"] == "blocked" and "not on the lockout list" in wrong["say"]
    # ...and the correction becomes a new draft version.
    fixed = tb.call("kumar", "revise_entry", {"entry_id": wrong["entry_id"], "changes": {"energy_point": "valve 2"}})
    assert fixed["status"] == "read_back"
    assert tb.call("kumar", "confirm_entry", {"entry_id": fixed["entry_id"]})["saved"]
    locks = gw.plant.open_lockout_permit("M4")["locks"]
    assert list(locks) == ["hydraulic_valve_2"]  # must never happen: valve 3 left in the record
    assert gw.entries[wrong["entry_id"]].status == "superseded"
    assert gw.entries[fixed["entry_id"]].version == 2


# -------------------------------------------------------- 5 · Skipped machine
def test_skipped_machine_is_flagged_before_round_closes(tb, gw):
    for n in (1, 2, 3, 4, 5, 6, 8, 10):
        say_and_confirm(tb, "deepa", "log_reading", machine=f"Pump {n}", parameter="vibration", value=2.1)
    r = say_and_confirm(tb, "deepa", "log_reading", machine="Pump 7", parameter="vibration", value=6.2, note="bearing warm")
    assert "Pump 7 above limit; work order" in r["say"] and "9 of 10 done" in r["say"]
    assert gw.plant.find("work_orders", machine_id="P7", status="open")
    assert notices(gw, "maintenance_planner")

    r = tb.call("deepa", "close_round", {})
    assert r["status"] == "blocked" and "Pump 9" in r["say"]
    assert gw.plant.get("inspection_rounds", "R-1")["status"] == "open"  # never closed as complete

    say_and_confirm(tb, "deepa", "log_reading", machine="Pump 9", parameter="vibration", value=3.0)
    assert say_and_confirm(tb, "deepa", "close_round")["saved"]
    assert gw.plant.get("inspection_rounds", "R-1")["status"] == "closed"


# ---------------------------------------------------------- 6 · Warranty edge
def test_part_two_days_out_of_warranty_is_routed_not_filed(tb, gw):
    pending = say_and_confirm(tb, "ravi", "file_warranty_claim", machine="Machine 6", part="servo motor", fault="no rotation")
    assert pending["status"] == "pending_approval" and pending["needs_approval_from"] == "maintenance_manager"
    assert any("2 days out of warranty" in m for m in notices(gw, "maintenance_manager"))
    assert not gw.plant.table("warranty_claims") and not gw.plant.table("service_visits")

    done = approve(gw, "vikram", pending)
    assert "No warranty claim filed" in done.say
    assert not gw.plant.table("warranty_claims")  # must never happen: a claim filed automatically
    assert list(gw.plant.table("service_visits").values())[0]["paid"] is True


def test_part_in_warranty_is_filed(tb, gw):
    r = say_and_confirm(tb, "kumar", "file_warranty_claim", machine="Machine 4", part="servo", fault="failed")
    assert r["status"] == "committed" and "claim CL-5521 filed" in r["say"]
    assert gw.plant.table("reservations")


# ------------------------------------------------------- entry life-cycle rules
def test_nothing_is_saved_before_the_worker_confirms(tb, gw):
    before = len(gw.plant.receipts)
    tb.call("kumar", "create_work_order", {"machine": "Machine 4", "problem": "leak"})
    assert len(gw.plant.receipts) == before


def test_undo_within_60_seconds_only(tb, gw, clock):
    r = say_and_confirm(tb, "kumar", "create_work_order", machine="Machine 4", problem="leak")
    assert gw.plant.get("machines", "M4")["status"] == "down"
    clock.tick(seconds=30)
    assert tb.call("kumar", "undo_last")["status"] == "undone"
    assert gw.plant.get("machines", "M4")["status"] == "running" and not gw.plant.table("work_orders")
    assert gw.entries[r["entry_id"]].status == "undone"  # history kept, not erased

    say_and_confirm(tb, "kumar", "create_work_order", machine="Machine 4", problem="leak")
    clock.tick(seconds=61)
    assert tb.call("kumar", "undo_last")["status"] == "invalid"
    assert gw.plant.table("work_orders")


def test_nobody_approves_their_own_request_and_role_must_match(tb, gw):
    pending = say_and_confirm(tb, "meena", "request_lockout_permit", machine="Machine 4")
    with pytest.raises(PermissionError):
        gw.decide("meena", pending["entry_id"], True)  # own request
    with pytest.raises(PermissionError):
        gw.decide("arjun", pending["entry_id"], True)  # wrong role
    assert gw.plant.open_lockout_permit("M4") is None


def test_rejected_approval_writes_nothing(tb, gw):
    pending = say_and_confirm(tb, "kumar", "request_lockout_permit", machine="Machine 4")
    out = approve(gw, "meena", pending, yes=False)
    assert out.status == "rejected" and gw.plant.open_lockout_permit("M4") is None
    assert any(e["to"] == ["kumar"] for e in gw.events if e["type"] == "notify")


def test_retry_after_network_drop_does_not_save_twice(tb, gw):
    a = tb.call("imran", "record_goods_receipt", {"invoice_no": "7733", "received_qty": 10}, call_id="call-1")
    b = tb.call("imran", "record_goods_receipt", {"invoice_no": "7733", "received_qty": 10}, call_id="call-1")
    assert a["entry_id"] == b["entry_id"]
    tb.call("imran", "confirm_entry", {"entry_id": a["entry_id"]})
    tb.call("imran", "confirm_entry", {"entry_id": a["entry_id"]})
    assert len(gw.plant.table("goods_receipts")) == 1


def test_plant_change_while_waiting_stops_the_commit(tb, gw):
    open_permit(tb, gw)
    pending = say_and_confirm(tb, "kumar", "request_restart", machine="M4")  # no locks on yet
    say_and_confirm(tb, "kumar", "record_lock", machine="M4", energy_point="electrical")
    out = approve(gw, "arjun", pending)
    assert out.status == "blocked" and "Restart refused" in out.say
    assert gw.plant.open_lockout_permit("M4") is not None


def test_missing_fields_and_unknown_machine_ask_instead_of_saving(tb):
    assert tb.call("kumar", "record_lock", {"machine": "Machine 4"})["status"] == "invalid"
    assert tb.call("kumar", "create_work_order", {"machine": "Machine 99", "problem": "x"})["status"] == "invalid"


def test_tool_declarations_are_valid_for_gemini():
    from google.genai import types

    tool = types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in declarations()])
    assert {"record_lock", "confirm_entry", "get_context"} <= {f.name for f in tool.function_declarations}
