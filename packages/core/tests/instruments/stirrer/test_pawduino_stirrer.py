"""PawduinoStirrer over a faked serial link: commands sent, error mapping, polling."""

from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import serial as real_serial

from cubos.instruments.controllers import pawduino as link_module
from cubos.instruments.controllers.pawduino import PawduinoLink
from cubos.instruments.stirrer.exceptions import (
    StirrerCommandError,
    StirrerConnectionError,
    StirrerTimeoutError,
)
from cubos.instruments.stirrer.vendors import pawduino as stirrer_module
from cubos.instruments.stirrer.vendors.pawduino import PawduinoStirrer, parse_status

PORT = "/dev/ttyACM0"
HELLO = 'OK:{"msg":"Hello from Pawduino!"}'
STIRRING_600 = 'OK:{"msg":"Stirring","v":[600.00,0.00]}'
STIRRING_900 = 'OK:{"msg":"Stirring","v":[900.00,0.00]}'
OFF = 'OK:{"msg":"Stirrer off"}'
RUNNING = 'OK:{"target":600,"setpoint":600,"rpm":598.0,"duty":0.500,"stalled":0,"left_s":12}'
STOPPED = 'OK:{"target":0,"setpoint":0,"rpm":0.0,"duty":0.000,"stalled":0,"left_s":-1}'
STALLED = 'OK:{"target":0,"setpoint":0,"rpm":0.0,"duty":0.000,"stalled":1,"left_s":-1}'


def _fake_serial(replies):
    ser = MagicMock()
    ser.is_open = True
    ser.in_waiting = 0
    ser.readline.side_effect = [reply.encode() + b"\n" for reply in replies]
    return ser


def _silent_after_hello(ser):
    lines = iter([HELLO.encode() + b"\n"])
    ser.readline.side_effect = lambda: next(lines, b"")


def _sent(ser):
    return [call.args[0].decode().strip() for call in ser.write.call_args_list]


def _status_messages(caplog):
    return [message for message in caplog.messages if message.startswith("Stirrer status:")]


@pytest.fixture
def linked():
    """Build stirrers on an already-open fake link; stop their pollers afterwards."""
    made = []

    def make(replies, **kwargs):
        stirrer = PawduinoStirrer(port=PORT, name="stirrer_1", **kwargs)
        ser = _fake_serial(replies)
        link = PawduinoLink.acquire(PORT)
        link._serial = ser
        link._holders = 1
        stirrer._link = link
        made.append(stirrer)
        return stirrer, ser

    yield make
    for stirrer in made:
        stirrer._stop_poller()


@pytest.fixture
def plug_in(monkeypatch):
    """Let PawduinoLink.connect open a fake port that answers hello, then *replies*."""

    def plug(replies=(), *, open_error=None):
        ser = _fake_serial([HELLO, *replies])

        def open_serial(**kwargs):
            if open_error is not None:
                raise open_error
            return ser

        monkeypatch.setattr(link_module.serial, "Serial", open_serial)
        monkeypatch.setattr(
            link_module, "time",
            SimpleNamespace(sleep=lambda seconds: None, monotonic=time.monotonic),
        )
        return ser

    return plug


class _FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = _FakeClock()
    monkeypatch.setattr(stirrer_module, "time", fake)
    return fake


class TestParseStatus:
    @pytest.mark.parametrize("reply", ["OK:not json", "no colon at all", "OK:"])
    def test_unparseable_reply_is_a_command_error(self, reply):
        with pytest.raises(StirrerCommandError, match="Unparseable stirrer status"):
            parse_status(reply)

    def test_stall_flag_and_untimed_stir(self):
        status = parse_status(STALLED)
        assert status.stalled is True
        assert status.seconds_left is None
        assert not status.running


class TestConnect:
    def test_connect_stops_the_stirrer_and_reads_status(self, plug_in, caplog):
        caplog.set_level(logging.INFO)
        ser = plug_in([OFF, STOPPED])
        stirrer = PawduinoStirrer(port=PORT, name="stirrer_1")
        stirrer.connect()
        assert _sent(ser) == ["0", "30,0", "31"]
        assert stirrer.health_check() is True
        assert len(stirrer.readings) == 1
        assert "Connected to stirrer on /dev/ttyACM0 (stopped; last rpm 0)" in caplog.messages

    def test_port_that_cannot_open_is_a_connection_error(self, plug_in):
        plug_in(open_error=real_serial.SerialException("busy"))
        stirrer = PawduinoStirrer(port=PORT)
        with pytest.raises(StirrerConnectionError, match="Cannot open serial port"):
            stirrer.connect()
        assert stirrer._link is None
        assert stirrer.health_check() is False

    def test_empty_port_is_a_connection_error(self):
        stirrer = PawduinoStirrer(port="")
        with pytest.raises(StirrerConnectionError, match="non-empty"):
            stirrer.connect()
        assert stirrer._link is None

    def test_firmware_without_status_command_releases_the_port(self, plug_in):
        ser = plug_in([OFF, "ERR:Unknown command"])
        stirrer = PawduinoStirrer(port=PORT)
        with pytest.raises(StirrerConnectionError, match="did not accept stirrer commands"):
            stirrer.connect()
        assert _sent(ser) == ["0", "30,0", "31"]
        assert stirrer._link is None
        ser.close.assert_called_once()

    def test_board_silent_after_hello_times_out_and_releases_the_port(self, plug_in):
        ser = plug_in()
        _silent_after_hello(ser)
        stirrer = PawduinoStirrer(port=PORT, command_timeout=0.05)
        with pytest.raises(StirrerConnectionError, match="Timed out"):
            stirrer.connect()
        assert _sent(ser) == ["0", "30,0"]
        assert stirrer._link is None
        ser.close.assert_called_once()


class TestDisconnect:
    def test_disconnect_stops_poller_and_motor_then_closes_port(self, linked, caplog):
        caplog.set_level(logging.INFO)
        stirrer, ser = linked([STIRRING_600, OFF], status_poll_s=60)
        stirrer.set_stirrer_params(600)
        poller = stirrer._poller
        stirrer.disconnect()
        assert not poller.is_alive()
        assert stirrer._poller is None
        assert _sent(ser) == ["30,600.0", "30,0"]
        ser.close.assert_called_once()
        assert stirrer.health_check() is False
        assert "Disconnected from stirrer" in caplog.messages

    def test_failed_stop_is_logged_and_the_port_still_released(self, linked, caplog):
        caplog.set_level(logging.WARNING)
        stirrer, ser = linked(["ERR:busy"])
        stirrer.disconnect()
        assert any(
            message.startswith("Stirrer stop on disconnect failed")
            for message in caplog.messages
        )
        ser.close.assert_called_once()
        assert stirrer._link is None

    def test_disconnect_without_a_link_sends_nothing(self, caplog):
        caplog.set_level(logging.INFO)
        stirrer = PawduinoStirrer(port=PORT)
        stirrer.disconnect()
        assert stirrer.health_check() is False
        assert "Disconnected from stirrer" in caplog.messages

    def test_offline_is_always_healthy(self):
        assert PawduinoStirrer(offline=True).health_check() is True


class TestSetAndGet:
    def test_offline_zero_rpm_stops_the_simulation(self):
        stirrer = PawduinoStirrer(offline=True, status_poll_s=0.01)
        stirrer.connect()
        assert stirrer.set_stirrer_params(600) == 600.0
        assert stirrer._poller is None
        assert stirrer.get_stirrer_params().running
        assert stirrer.set_stirrer_params(0) == 0.0
        assert not stirrer.get_stirrer_params().running

    @pytest.mark.parametrize("reply", [
        "OK:Stirring",
        'OK:{"msg":"Stirring"}',
        'OK:{"msg":"Stirring","v":[]}',
        'OK:{"msg":"Stirring","v":null}',
    ])
    def test_unparseable_set_reply_returns_requested_rpm(self, linked, reply):
        stirrer, ser = linked([reply])
        assert stirrer.set_stirrer_params(750) == 750.0
        assert _sent(ser) == ["30,750.0"]

    def test_firmware_error_is_a_command_error_and_starts_no_poller(self, linked):
        stirrer, _ = linked(["ERR:Unknown command"], status_poll_s=60)
        with pytest.raises(StirrerCommandError, match="Unknown command"):
            stirrer.set_stirrer_params(600)
        assert stirrer._poller is None

    def test_command_without_a_link_is_a_command_error(self):
        stirrer = PawduinoStirrer(port=PORT)
        with pytest.raises(StirrerCommandError, match="Not connected"):
            stirrer.get_stirrer_params()
        assert stirrer.readings == []

    def test_link_timeout_is_a_stirrer_timeout(self, linked):
        stirrer, ser = linked([], command_timeout=0.05)
        ser.readline.side_effect = None
        ser.readline.return_value = b""
        with pytest.raises(StirrerTimeoutError, match="Timed out"):
            stirrer.get_stirrer_params()


class TestWaitUntilStopped:
    def test_reads_and_logs_status_each_second_until_stopped(self, linked, clock, caplog):
        caplog.set_level(logging.INFO)
        stirrer, ser = linked([RUNNING, RUNNING, STOPPED])
        status = stirrer.wait_until_stopped(timeout=30)
        assert not status.running
        assert _sent(ser) == ["31", "31", "31"]
        assert clock.sleeps == [1.0, 1.0]
        assert [at for at, _ in stirrer.readings] == [1000.0, 1001.0, 1002.0]
        assert _status_messages(caplog) == [
            "Stirrer status: rpm 598, setpoint 600, target 600, duty 0.500, 12 s left",
            "Stirrer status: rpm 598, setpoint 600, target 600, duty 0.500, 12 s left",
            "Stirrer status: rpm 0, setpoint 0, target 0, duty 0.000",
        ]

    def test_still_running_at_the_deadline_times_out(self, linked, clock):
        stirrer, ser = linked([RUNNING] * 4)
        with pytest.raises(StirrerTimeoutError, match="still at target 600 rpm after 3 s"):
            stirrer.wait_until_stopped(timeout=3)
        assert _sent(ser) == ["31"] * 4
        assert clock.sleeps == [1.0, 1.0, 1.0]

    def test_stall_is_logged(self, linked, clock, caplog):
        caplog.set_level(logging.INFO)
        stirrer, _ = linked([STALLED])
        status = stirrer.wait_until_stopped(timeout=30)
        assert status.stalled
        assert _status_messages(caplog) == [
            "Stirrer status: rpm 0, setpoint 0, target 0, duty 0.000, STALLED",
        ]
        assert clock.sleeps == []

    def test_wait_takes_over_from_the_background_poller(self, linked, clock):
        stirrer, ser = linked([STIRRING_600, STOPPED], status_poll_s=60)
        stirrer.set_stirrer_params(600)
        poller = stirrer._poller
        assert poller.is_alive()
        stirrer.wait_until_stopped(timeout=30)
        assert stirrer._poller is None
        assert not poller.is_alive()
        assert _sent(ser) == ["30,600.0", "31"]


class TestStatusPoller:
    def test_poller_logs_status_until_the_stir_ends(self, linked, caplog):
        caplog.set_level(logging.INFO)
        stirrer, ser = linked([STIRRING_600, RUNNING, STOPPED], status_poll_s=0.01)
        stirrer.set_stirrer_params(600)
        poller = stirrer._poller
        assert poller.name == "stirrer_1-status" and poller.daemon
        poller.join(timeout=5)
        assert not poller.is_alive()
        assert _sent(ser) == ["30,600.0", "31", "31"]
        assert [status.running for _, status in stirrer.readings] == [True, False]
        assert len(_status_messages(caplog)) == 2

    def test_failed_poll_is_logged_and_polling_continues(self, linked, caplog):
        caplog.set_level(logging.INFO)
        stirrer, ser = linked([STIRRING_600, "ERR:busy", STOPPED], status_poll_s=0.01)
        stirrer.set_stirrer_params(600)
        stirrer._poller.join(timeout=5)
        assert not stirrer._poller.is_alive()
        assert _sent(ser) == ["30,600.0", "31", "31"]
        assert any(
            message.startswith("Stirrer status poll failed") and "busy" in message
            for message in caplog.messages
        )
        assert len(stirrer.readings) == 1

    def test_speed_change_keeps_one_poller_and_stop_ends_it(self, linked):
        stirrer, ser = linked([STIRRING_600, STIRRING_900, OFF, STOPPED], status_poll_s=60)
        stirrer.set_stirrer_params(600)
        first = stirrer._poller
        assert stirrer.set_stirrer_params(900) == 900.0
        assert stirrer._poller is first and first.is_alive()
        assert stirrer.set_stirrer_params(0) == 0.0
        assert stirrer._poller is None
        assert not first.is_alive()
        assert _sent(ser) == ["30,600.0", "30,900.0", "30,0", "31"]
