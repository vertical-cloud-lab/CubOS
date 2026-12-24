"""Shared stirrer argument checks, the mock vendor, the simulation, and `stir` edge cases."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from cubos.instruments.stirrer import StirrerParams
from cubos.instruments.stirrer.exceptions import StirrerConfigError, StirrerTimeoutError
from cubos.instruments.stirrer.vendors._sim import SimulatedStirrer
from cubos.instruments.stirrer.vendors.mock import MockStirrer
from cubos.protocol_engine.commands.stir import stir
from cubos.protocol_engine.errors import ProtocolExecutionError
from cubos.protocol_engine.runtime import ProtocolContext


def _context(instruments):
    return ProtocolContext(
        gantry=SimpleNamespace(instruments=instruments, safe_z=100.0), deck=None,
    )


class _ScriptedWaitStirrer(MockStirrer):
    """Mock stirrer whose blocking wait ends the way the test says."""

    def __init__(self, outcome, **kwargs):
        super().__init__(**kwargs)
        self._outcome = outcome

    def wait_until_stopped(self, timeout):
        self.actuation_log.append(f"wait_until_stopped {timeout:g}")
        if isinstance(self._outcome, Exception):
            raise self._outcome
        self._sim.stop()
        return self._outcome


class TestValidateStirrerParams:
    @pytest.mark.parametrize("rpm", ["fast", None, [600]])
    def test_rpm_must_be_a_number(self, rpm):
        stirrer = MockStirrer()
        with pytest.raises(StirrerConfigError, match="rpm must be a number"):
            stirrer.set_stirrer_params(rpm)
        assert stirrer.actuation_log == []

    @pytest.mark.parametrize("seconds", ["a minute", [60]])
    def test_seconds_must_be_a_number(self, seconds):
        stirrer = MockStirrer()
        with pytest.raises(StirrerConfigError, match="seconds must be a number"):
            stirrer.set_stirrer_params(600, seconds)
        assert stirrer.actuation_log == []

    def test_nan_rpm_is_rejected(self):
        with pytest.raises(StirrerConfigError, match="rpm must be >= 0"):
            MockStirrer().validate_stirrer_params(float("nan"))


class TestMockStirrer:
    def test_connect_resets_to_stopped_and_reports_healthy(self, caplog):
        caplog.set_level(logging.INFO)
        stirrer = MockStirrer(name="stirrer_1")
        stirrer.set_stirrer_params(600)
        stirrer.connect()
        assert not stirrer.get_stirrer_params().running
        assert stirrer.health_check() is True
        assert "MockStirrer connected (offline)" in caplog.messages

    def test_disconnect_stops_a_timed_stir(self):
        stirrer = MockStirrer()
        stirrer.set_stirrer_params(600, 30)
        assert stirrer.get_stirrer_params().seconds_left is not None
        stirrer.disconnect()
        assert stirrer.get_stirrer_params() == StirrerParams()


class TestSimulatedStirrer:
    def test_timed_stir_ramps_to_target_then_stops_itself(self):
        now = [0.0]
        sim = SimulatedStirrer(clock=lambda: now[0])
        assert sim.set(600, 30) == 600.0
        now[0] = 2.0
        ramping = sim.status()
        assert (ramping.setpoint_rpm, ramping.rpm, ramping.seconds_left) == (300.0, 300.0, 28.0)
        now[0] = 10.0
        assert sim.status().setpoint_rpm == 600.0
        now[0] = 30.0
        assert sim.status() == StirrerParams()
        assert sim.target == 0.0


class TestStirCommandEdgeCases:
    @pytest.mark.parametrize("wait", [None, False])
    def test_stop_with_seconds_is_rejected_before_any_command(self, wait):
        stirrer = MockStirrer()
        with pytest.raises(ProtocolExecutionError, match="`seconds` needs a non-zero rpm"):
            stir(_context({"stirrer_1": stirrer}), instrument="stirrer_1",
                 rpm=0, seconds=30, wait=wait)
        assert stirrer.actuation_log == []

    def test_stall_during_a_blocking_stir_is_logged(self, caplog):
        stirrer = _ScriptedWaitStirrer(StirrerParams(stalled=True))
        with caplog.at_level(logging.WARNING, logger="protocol"):
            stir(_context({"stirrer_1": stirrer}), instrument="stirrer_1",
                 rpm=600, seconds=45)
        assert stirrer.actuation_log == ["set_stirrer_params 600 45s", "wait_until_stopped 55"]
        assert "stir: stirrer_1 stalled during the stir and stopped itself." in caplog.messages

    def test_blocking_stir_that_ends_cleanly_logs_no_warning(self, caplog):
        stirrer = _ScriptedWaitStirrer(StirrerParams())
        with caplog.at_level(logging.WARNING, logger="protocol"):
            stir(_context({"stirrer_1": stirrer}), instrument="stirrer_1",
                 rpm=600, seconds=45)
        assert caplog.messages == []

    def test_overrunning_stir_is_a_protocol_error(self):
        stirrer = _ScriptedWaitStirrer(StirrerTimeoutError("still at target 600 rpm"))
        with pytest.raises(ProtocolExecutionError, match="stir: still at target 600 rpm"):
            stir(_context({"stirrer_1": stirrer}), instrument="stirrer_1",
                 rpm=600, seconds=45)
