"""Spoken step names on Line 1 resolve to the right checklist step, whatever the word order.

Found by the agents: Audrey recorded "torque anchor bolt", which matched the already-done "anchor bolt" step, so every
torque reading was refused as already recorded and the bike could never be released."""

import pytest

from audrey.plant import Plant


@pytest.mark.parametrize("said, step", [
    ("torque anchor bolt", "anchor_torque"), ("anchor bolt torque", "anchor_torque"), ("torque", "anchor_torque"),
    ("anchor bolt", "anchor_bolt"), ("cable anchor bolt done", "anchor_bolt"), ("anchor bolt tightened", "anchor_bolt"),
    ("rear brake cable fitted", "rear_cable"), ("peeche ka cable", "rear_cable"), ("front brake fitted", "front_brake"),
    ("rear brake", "rear_brake"),
])
def test_brake_station_steps(said, step):
    assert Plant().resolve_step("L1-S3", said)["id"] == step
