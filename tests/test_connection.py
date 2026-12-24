"""Connection loss and failure paths, against simulated wands."""

from __future__ import annotations

import asyncio

import pytest
from conftest import FakeClient, FakeKanoClient, FakeMagicCasterClient

import wandpy
from wandpy import ButtonEvent, KanoWand, NotConnectedError, Wand, WandError, WandType
from wandpy.drivers.kano import KanoUUIDs
from wandpy.drivers.magic_caster import MagicCasterUUIDs

ADDRESS = "AA:BB:CC:DD:EE:FF"
NOTIFY = MagicCasterUUIDs.NOTIFY


@pytest.fixture
def fast_sleep(monkeypatch):
    """Shorten the reconnection delays."""
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(min(s, 0.01)))


def dropping_during_info(base, *attempts):
    """A wand whose link drops while connect() number N reads the device info."""

    class Dropping(base):
        def _maybe_drop(self):
            if self.is_connected and FakeClient.instances.index(self) + 1 in attempts:
                self.drop()

        def on_write(self, uuid, data):
            if data == b"\x00":  # Magic Caster firmware version request
                self._maybe_drop()
            if self.is_connected:
                super().on_write(uuid, data)

        async def read_gatt_char(self, uuid):
            if uuid == KanoUUIDs.MAKER_NAME:
                self._maybe_drop()
            return await super().read_gatt_char(uuid)

    return Dropping


@pytest.mark.parametrize("base", [FakeKanoClient, FakeMagicCasterClient])
def test_drop_while_reconnecting_keeps_retrying(fake_ble, fast_sleep, base):
    fake_ble(dropping_during_info(base, 2, 3))

    async def scenario():
        wand = Wand(ADDRESS)
        connects = []
        wand.on_connect = lambda: connects.append(True)
        assert await wand.connect()
        FakeClient.instances[-1].drop()
        await asyncio.wait_for(wand._reconnect_task, 5)
        assert wand.is_connected and len(FakeClient.instances) == 4
        assert len(connects) == 2  # Failed attempts are not announced
        await wand.disconnect()

    asyncio.run(scenario())


@pytest.mark.parametrize("base", [FakeKanoClient, FakeMagicCasterClient])
def test_drop_during_first_connect_returns_false(fake_ble, base):
    fake_ble(dropping_during_info(base, 1))

    async def scenario():
        wand = Wand(ADDRESS)
        disconnects = []
        wand.on_disconnect = lambda: disconnects.append(True)
        assert await wand.connect() is False
        assert disconnects == [] and wand._reconnect_task is None

    asyncio.run(scenario())


def test_request_fails_with_wand_error_when_link_drops(fake_ble):
    class Silent(FakeMagicCasterClient):
        ANSWERS = {k: v for k, v in FakeMagicCasterClient.ANSWERS.items() if k != b"\xfc"}

    fake_ble(Silent)

    async def scenario():
        wand = Wand(ADDRESS, auto_reconnect=False)
        await wand.connect()
        calibration = asyncio.ensure_future(wand.calibrate_imu())
        await asyncio.sleep(0.01)
        FakeClient.instances[-1].drop()
        with pytest.raises(NotConnectedError):
            await asyncio.wait_for(calibration, 1)

    asyncio.run(scenario())


@pytest.mark.parametrize("ending", ["disconnect", "drop", "give_up"])
def test_waiters_fail_when_connection_ends(fake_ble, fast_sleep, ending):
    fake_ble(FakeMagicCasterClient)

    async def scenario():
        wand = Wand(ADDRESS, auto_reconnect=ending == "give_up")
        await wand.connect()
        waiters = [asyncio.ensure_future(wand.wait_for_spell()), asyncio.ensure_future(wand.wait_for_press())]
        await asyncio.sleep(0)
        if ending == "disconnect":
            await wand.disconnect()
        else:
            fake_ble(FakeClient)  # Reconnections only find an unsupported device
            FakeClient.instances[-1].drop()
        results = await asyncio.wait_for(asyncio.gather(*waiters, return_exceptions=True), 5)
        assert [type(r) for r in results] == [NotConnectedError] * 2

    asyncio.run(scenario())


def test_waiter_survives_a_reconnection(fake_ble, fast_sleep):
    fake_ble(FakeMagicCasterClient)

    async def scenario():
        wand = Wand(ADDRESS)
        await wand.connect()
        waiter = asyncio.ensure_future(wand.wait_for_spell())
        await asyncio.sleep(0)
        FakeClient.instances[-1].drop()
        await wand._reconnect_task
        FakeClient.instances[-1].notify(NOTIFY, b"\x24\x00\x00\x05Lumos")
        assert (await asyncio.wait_for(waiter, 1)).name == "Lumos"
        await wand.disconnect()

    asyncio.run(scenario())


class SlowClient(FakeMagicCasterClient):
    async def connect(self):
        await asyncio.sleep(0.05)
        await super().connect()


def test_concurrent_connects_share_one_connection(fake_ble):
    fake_ble(SlowClient)

    async def scenario():
        wand = Wand(ADDRESS)
        assert await asyncio.gather(wand.connect(), wand.connect()) == [True, True]
        assert len(FakeClient.instances) == 1
        await wand.disconnect()
        assert not FakeClient.instances[0].is_connected

    asyncio.run(scenario())


def test_disconnect_while_connecting(fake_ble):
    fake_ble(SlowClient)

    async def scenario():
        wand = Wand(ADDRESS)
        connecting = asyncio.ensure_future(wand.connect())
        await asyncio.sleep(0.01)
        await wand.disconnect()
        assert await connecting is False
        assert not any(c.is_connected for c in FakeClient.instances)

    asyncio.run(scenario())


def test_cancelled_connect_closes_the_link(fake_ble):
    class SlowStart(FakeMagicCasterClient):
        async def start_notify(self, uuid, handler):
            await asyncio.sleep(1)

    fake_ble(SlowStart)

    async def scenario():
        wand = Wand(ADDRESS)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(wand.connect(), 0.05)
        assert not FakeClient.instances[0].is_connected and not wand.is_connected

    asyncio.run(scenario())


def test_unsupported_device_is_not_retried(fake_ble, fast_sleep):
    fake_ble(FakeClient)

    async def scenario():
        wand = Wand(ADDRESS)
        disconnects = []
        wand.on_disconnect = lambda: disconnects.append(True)
        assert await wand.connect() is False
        await asyncio.sleep(0.01)
        assert disconnects == [] and wand._reconnect_task is None
        assert not FakeClient.instances[0].is_connected

    asyncio.run(scenario())


def test_required_type_is_enforced(fake_ble):
    fake_ble(FakeMagicCasterClient)

    async def scenario():
        for wand in (KanoWand(ADDRESS), Wand(ADDRESS, wand_type="kano")):
            assert await wand.connect() is False
            assert not FakeClient.instances[-1].is_connected

        # A detected type is not a requirement for the next connection
        wand = Wand(ADDRESS)
        assert await wand.connect()
        await wand.disconnect()
        fake_ble(FakeKanoClient)
        assert await wand.connect() and wand.wand_type == WandType.KANO
        await wand.disconnect()

    asyncio.run(scenario())


@pytest.mark.parametrize("client_cls", [FakeKanoClient, FakeMagicCasterClient])
@pytest.mark.parametrize("ending", ["disconnect", "drop"])
def test_held_button_is_released_when_connection_ends(fake_ble, client_cls, ending):
    fake_ble(client_cls)

    async def scenario():
        wand = Wand(ADDRESS, auto_reconnect=False, button_poll_interval_ms=10_000)
        events, buttons = [], []
        wand.on_button_event = lambda e, s: events.append(e)
        wand.on_buttons = buttons.append
        await wand.connect()
        client = FakeClient.instances[-1]
        if client_cls is FakeKanoClient:
            client.notify(KanoUUIDs.BUTTON, b"\x01")
        else:
            client.notify(NOTIFY, b"\x10\x0f")
        await asyncio.sleep(0.02)
        assert wand.is_button_pressed()

        if ending == "drop":
            client.drop()
        else:
            await wand.disconnect()
        await asyncio.sleep(0.01)
        assert events == [ButtonEvent.PRESSED, ButtonEvent.RELEASED]
        assert len(buttons) == 2 and not any(buttons[-1])
        assert not wand.is_button_pressed() and not wand.state.button_pressed
        assert not any(wand.state.buttons)

    asyncio.run(scenario())


def test_failure_reason_is_available(fake_ble):
    class Unreachable(FakeKanoClient):
        async def connect(self):
            raise OSError("adapter is off")

    async def scenario():
        wand = Wand(ADDRESS)
        fake_ble(Unreachable)
        assert await wand.connect() is False
        assert isinstance(wand.last_error, OSError)

        for attempt in (wandpy.connect(ADDRESS), Wand(ADDRESS).__aenter__()):
            with pytest.raises(ConnectionError, match="adapter is off") as caught:
                await attempt
            assert isinstance(caught.value.__cause__, OSError)

        fake_ble(FakeClient)
        assert await wand.connect() is False
        assert isinstance(wand.last_error, WandError) and "supported wand" in str(wand.last_error)

        fake_ble(FakeKanoClient)
        assert await wand.connect() and wand.last_error is None
        await wand.disconnect()

    asyncio.run(scenario())


def test_giving_up_reconnection_is_reported(fake_ble, fast_sleep):
    fake_ble(FakeKanoClient)

    async def scenario():
        wand = Wand(ADDRESS)
        gave_up = []
        wand.on_reconnect_failed = lambda: gave_up.append(wand.last_error)
        await wand.connect()
        fake_ble(FakeClient)  # Reconnections only find an unsupported device
        FakeClient.instances[-1].drop()
        await asyncio.wait_for(wand._reconnect_task, 5)
        assert len(gave_up) == 1 and isinstance(gave_up[0], WandError)
        assert len(FakeClient.instances) == 6

    asyncio.run(scenario())
