"""Regression tests of the orientation maths."""

from __future__ import annotations

import math

import pytest

from wandpy import QuaternionData
from wandpy.fusion import MAGIC_CASTER_TO_KANO_AXES, OrientationFilter


@pytest.mark.parametrize("pitch", [90, -90])
@pytest.mark.parametrize("yaw", [0, 30, 135])
def test_yaw_when_pointing_straight_up_or_down(pitch, yaw):
    y, p = math.radians(yaw) / 2, math.radians(pitch) / 2
    q = (
        math.cos(y) * math.sin(p),
        math.sin(y) * math.cos(p),
        -math.sin(y) * math.sin(p),
        math.cos(y) * math.cos(p),
    )
    # Larger than the wire scale, to hit the exact singularity despite rounding
    data = QuaternionData(*(round(c * 30000) for c in q), raw_bytes=b"")
    assert data.pitch == pitch and abs(data.yaw - yaw) < 0.2


@pytest.mark.parametrize("bias_dps", [0.0, 2.0])
def test_slow_turn_is_not_learned_as_bias(bias_dps):
    f = OrientationFilter(sample_rate=100.0, axis_map=MAGIC_CASTER_TO_KANO_AXES)
    for _ in range(500):  # At rest: learns the bias
        f.update((0.0, 0.0, math.radians(bias_dps)), (0.0, 0.0, 1.0))
    f.reset()
    for _ in range(1001):  # 60 degrees in 10 s
        f.update((0.0, 0.0, math.radians(bias_dps + 6.0)), (0.0, 0.0, 1.0))
    assert abs(QuaternionData.from_xyzw(*f.quaternion).yaw - 60.0) < 1.0
