"""A job played by agents (agents.py): the crew passes lines between the worker, Audrey and the approver,
and only the plant rules decide what is saved. Gemini is replaced here by a stand-in that answers from a list,
so the hand-offs are tested without a key; what the agents choose to say is not what is under test."""

import asyncio
from datetime import datetime

from audrey import stories
from audrey.agents import Crew, cast_of, function_tools
from audrey.gateway import Gateway
from audrey.plant import Plant


class StandIn:
    """Answers like three agents would: the worker from a list of lines, Audrey with one tool call per line."""

    def __init__(self, lines, calls, approve=True):
        self.lines, self.calls, self.approve, self.seen = list(lines), list(calls), approve, []

    async def turn(self, key, system, said, tools=None, as_json=False):
        self.seen.append((key, said))
        if key.startswith("worker:"):
            return {"text": self.lines.pop(0) if self.lines else "DONE", "calls": []}
        if key.startswith("approver:"):
            return {"text": '{"approve": %s, "note": "checked"}' % ("true" if self.approve else "false"), "calls": []}
        if isinstance(said, list) or said.startswith("PLANT NOTICE"):      # tool results or a notice came back: now she speaks
            return {"text": "ok", "calls": []}
        name, args = self.calls.pop(0)
        return {"text": "", "calls": [{"id": f"c{len(self.seen)}", "name": name, "args": args}]}


def fresh() -> Gateway:
    now = datetime(2026, 12, 5, 9, 0)
    return Gateway(plant=Plant(now=now), clock=lambda: now)


def play(story_id, brain) -> Gateway:
    gw = fresh()
    asyncio.run(Crew(lambda: gw, stories.find(story_id), brain=brain, pace=0).play())
    return gw


def test_the_rules_stop_a_low_torque_whatever_the_agents_say():
    brain = StandIn(["torque 4"], [("record_step", {"step": "anchor bolt torque", "value": 4})])
    gw = play("bike-brake-miss", brain)
    assert [e.status for e in gw.entries.values()] == ["blocked"]
    said = [(e["who"], e["text"]) for e in gw.events if e["type"] == "utterance"]
    assert said[0] == ("worker", "torque 4") and said[1][0] == "audrey"
    # the worker agent hears Audrey's answer on its next turn
    assert any(k == "worker:priya" and s.startswith("Audrey said:") for k, s in brain.seen)


def test_an_approval_goes_to_the_approver_agent_and_back_to_the_worker():
    brain = StandIn(["permit chahiye", "haan"], [("request_lockout_permit", {"machine": "Machine 4"}), ("confirm_entry", {"entry_id": "E-0001"})])
    gw = play("lockout", brain)
    decided = [e for e in gw.events if e["type"] == "decided"]
    assert decided and decided[0]["approver"] == "meena" and decided[0]["approve"]
    assert gw.entries["E-0001"].status == "committed"
    assert any(k == "audrey:kumar" and isinstance(s, str) and s.startswith("PLANT NOTICE") for k, s in brain.seen)


def test_every_area_scenario_has_a_brief_for_each_person_in_it():
    for s in stories.load()["stories"]:
        if not s.get("area"):
            continue
        for who in cast_of(s):
            assert s.get("brief") or s.get("briefs", {}).get(who), (s["id"], who)
    assert all(t["type"] == "function" and t["name"] for t in function_tools())
