"""Tests of the button state machine."""

from __future__ import annotations

import asyncio

import pytest

from wandpy import ButtonEvent
from wandpy.button import ButtonTracker


@pytest.mark.parametrize(
    "values, expected",
    [
        ((1, 0), [ButtonEvent.PRESSED, ButtonEvent.RELEASED]),  # Tap shorter than the debounce time
        ((1, 0, 1), [ButtonEvent.PRESSED]),  # Bounce: only the final value counts
    ],
)
def test_last_value_within_debounce_is_not_lost(values, expected):
    async def scenario():
        events = []
        tracker = ButtonTracker(lambda e, s: events.append(e), debounce_ms=20, hold_delay_ms=10_000)
        for value in values:
            await tracker.process(value)
        assert events == [ButtonEvent.PRESSED]
        await asyncio.sleep(0.05)
        assert events == expected
        assert tracker.state.is_pressed == bool(values[-1])
        tracker.release()

    asyncio.run(scenario())


def test_release_discards_pending_value():
    async def scenario():
        events = []
        tracker = ButtonTracker(lambda e, s: events.append(e), debounce_ms=20)
        for value in (1, 0, 1):
            await tracker.process(value)
        tracker.release()
        await asyncio.sleep(0.05)
        assert events == [ButtonEvent.PRESSED, ButtonEvent.RELEASED]

    asyncio.run(scenario())
