"""Regression tests of the Magic Caster driver."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest
from conftest import FakeClient, FakeMagicCasterClient

from wandpy import Color, LedGroup, LedPattern, Macro, Wand

ADDRESS = "AA:BB:CC:DD:EE:FF"
TIP_OFF = [b"\x60", b"\x42\x00\x00\x00\x00"]


def with_wand(fake_ble, test):
    """Run `test(wand, client)` on a connected Magic Caster."""
    fake_ble(FakeMagicCasterClient)

    async def scenario():
        async with Wand(ADDRESS, imu_streaming=False) as wand:
            client = FakeClient.instances[-1]
            client.writes.clear()
            await test(wand, client)

    asyncio.run(scenario())


def test_led_pattern_duration(fake_ble):
    async def check(wand, client):
        await wand.set_led(Color.RED, LedPattern.BLINK, duration_ms=30)
        assert client.commands()[-1][0] == 0x68
        await asyncio.sleep(0.06)
        assert client.commands()[-2:] == TIP_OFF

    with_wand(fake_ble, check)


@pytest.mark.parametrize(
    "next_effect",
    [
        lambda wand: wand.set_led(Color.BLUE),
        lambda wand: wand.led_off(),
        lambda wand: wand.stop_macro(),
        lambda wand: wand.play_macro(Macro().buzz(10), replace=True),
    ],
)
def test_led_duration_does_not_cut_the_next_effect(fake_ble, next_effect):
    async def check(wand, client):
        await wand.set_led(Color.RED, LedPattern.BLINK, duration_ms=30)
        await next_effect(wand)
        before = client.commands()
        await asyncio.sleep(0.06)
        assert client.commands() == before

    with_wand(fake_ble, check)


@pytest.mark.parametrize("limit, warns", [(244, False), (20, True)])
def test_packet_size_warning_uses_the_real_limit(fake_ble, caplog, limit, warns):
    async def check(wand, client):
        client.services.get_characteristic = lambda uuid: SimpleNamespace(max_write_without_response_size=limit)
        with caplog.at_level(logging.WARNING, logger="wandpy"):
            await wand.play_macro(Macro().led(Color.RED, LedGroup.ALL))  # 29 bytes
        assert ("exceeds" in caplog.text) == warns

    with_wand(fake_ble, check)
