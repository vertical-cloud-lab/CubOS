"""Tests for the stirrer interface, its vendors, and deck-mounted handling."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from cubos.gantry.instrument_loader import _instantiate_instruments
from cubos.gantry.instrument_mount import InstrumentedGantry
from cubos.instruments.base_instrument import BaseInstrument
from cubos.instruments.camera.vendors.mount_only import MountOnlyCamera
from cubos.instruments.controllers.pawduino import PawduinoLink
from cubos.instruments.registry import (
    get_instrument_class,
    get_mount,
    is_deck_mounted,
)
from cubos.instruments.stirrer import StirrerParams
from cubos.instruments.stirrer.exceptions import (
    StirrerConfigError,
    StirrerConnectionError,
)
from cubos.instruments.stirrer.interface import StirrerInstrument
from cubos.instruments.stirrer.vendors.mock import MockStirrer
from cubos.instruments.stirrer.vendors.pawduino import PawduinoStirrer, parse_status
from cubos.protocol_engine.commands._summaries import stir as stir_summary
from cubos.protocol_engine.commands.stir import stir
from cubos.protocol_engine.errors import ProtocolExecutionError
from cubos.protocol_engine.runtime import ProtocolContext

STATUS_RUNNING = 'OK:{"target":600,"setpoint":300,"rpm":290.0,"duty":0.412,"stalled":0,"left_s":-1}'
STATUS_STOPPED = 'OK:{"target":0,"setpoint":0,"rpm":0.0,"duty":0.000,"stalled":0,"left_s":-1}'


@pytest.fixture(autouse=True)
def _fresh_links():
    PawduinoLink.reset_registry()
    yield
    PawduinoLink.reset_registry()


def _linked_stirrer(responses, **kwargs):
    """Pawduino stirrer on a pre-opened mocked link (bypassing connect)."""
    stirrer = PawduinoStirrer(port="/dev/ttyACM0", **kwargs)
    ser = MagicMock()
    ser.is_open = True
    ser.in_waiting = 0
    ser.readline.side_effect = [r.encode() + b"\n" for r in responses]
    link = PawduinoLink.acquire("/dev/ttyACM0")
    link._serial = ser
    link._holders = 1
    stirrer._link = link
    return stirrer, ser


def _sent(ser):
    return [c.args[0].decode().strip() for c in ser.write.call_args_list]


class FakeGantry:
    def __init__(self, instruments):
        self.instruments = instruments
        self.safe_z = 100.0


def _context(instruments):
    return ProtocolContext(gantry=FakeGantry(instruments), deck=None)


class TestRegistry:
    def test_stirrer_is_deck_mounted(self):
        assert get_mount("stirrer") == "deck"
        assert is_deck_mounted("stirrer")

    def test_head_types_default_to_head(self):
        assert get_mount("pipette") == "head"
        assert not is_deck_mounted("capper")

    def test_vendors_resolve(self):
        assert get_instrument_class("stirrer", "pawduino") is PawduinoStirrer
        assert get_instrument_class("stirrer", "mock") is MockStirrer
        assert issubclass(PawduinoStirrer, StirrerInstrument)
        assert issubclass(StirrerInstrument, BaseInstrument)


class TestLoader:
    def test_loader_marks_instance_deck_mounted(self):
        instruments = _instantiate_instruments(
            {
                "stirrer_1": {"type": "stirrer", "vendor": "pawduino",
                              "port": "/dev/ttyACM0", "offset_x": 0.0,
                              "offset_y": 0.0, "depth": 0.0},
                "cam": {"type": "camera", "vendor": "mount_only"},
            },
            mock_mode=True,
        )
        assert instruments["stirrer_1"].is_deck_mounted
        assert not instruments["cam"].is_deck_mounted

    @pytest.mark.parametrize("field", ["offset_x", "offset_y", "depth"])
    def test_loader_rejects_head_geometry_on_deck_instrument(self, field):
        with pytest.raises(ValueError, match="deck-mounted"):
            _instantiate_instruments(
                {"stirrer_1": {"type": "stirrer", "vendor": "mock", field: 5.0}},
            )

    def test_loader_rejects_unknown_fields(self):
        with pytest.raises(ValueError, match="unsupported YAML"):
            _instantiate_instruments(
                {"stirrer_1": {"type": "stirrer", "vendor": "pawduino",
                               "channel": 2}},
            )


class TestGantryHandling:
    def test_head_cannot_move_to_deck_instrument(self):
        gantry = InstrumentedGantry(
            controller=None,
            instruments={"stirrer_1": MockStirrer(), "cam": MountOnlyCamera(offline=True)},
        )
        with pytest.raises(ValueError, match="deck-mounted"):
            gantry._resolve_instrument("stirrer_1")
        assert list(gantry.head_instruments) == ["cam"]

    def test_disconnect_stops_stirrers(self):
        stirrer = MockStirrer()
        stirrer.set_stirrer_params(600)
        gantry = InstrumentedGantry(controller=None, instruments={"stirrer_1": stirrer})
        gantry.disconnect_instruments()
        assert stirrer.actuation_log[-1] == "set_stirrer_params 0"
        assert not stirrer.get_stirrer_params().running

    def test_disconnect_proceeds_when_stop_fails(self):
        stirrer = MockStirrer()
        disconnected = []

        def failing_stop():
            raise RuntimeError("dead board")

        stirrer.stop = failing_stop
        original = stirrer.disconnect
        stirrer.disconnect = lambda: disconnected.append(True) or original()
        gantry = InstrumentedGantry(controller=None, instruments={"stirrer_1": stirrer})
        gantry.disconnect_instruments()
        assert disconnected == [True]


class TestPawduinoStirrer:
    def test_set_stirrer_params_sends_30_with_seconds(self):
        stirrer, ser = _linked_stirrer(['OK:{"msg":"Stirring","v":[600.00,90.00]}'])
        assert stirrer.set_stirrer_params(600, 90) == 600.0
        assert _sent(ser) == ["30,600.0,90.0"]

    def test_set_stirrer_params_untimed(self):
        stirrer, ser = _linked_stirrer(['OK:{"msg":"Stirring","v":[400.00,0.00]}'])
        stirrer.set_stirrer_params(400)
        assert _sent(ser) == ["30,400.0"]

    def test_stop_sends_30_0_then_reads_status(self):
        stirrer, ser = _linked_stirrer(['OK:{"msg":"Stirrer off"}', STATUS_STOPPED])
        stirrer.stop()
        assert _sent(ser) == ["30,0", "31"]

    def test_get_stirrer_params_sends_31_and_parses(self):
        stirrer, _ = _linked_stirrer([STATUS_RUNNING])
        params = stirrer.get_stirrer_params()
        assert isinstance(params, StirrerParams)
        assert params.target_rpm == 600 and params.rpm == 290.0
        assert params.duty == pytest.approx(0.412)
        assert params.seconds_left is None and not params.stalled
        assert params.running

    def test_set_stirrer_params_zero_sends_30_0_then_31(self):
        stirrer, ser = _linked_stirrer(['OK:{"msg":"Stirrer off"}', STATUS_STOPPED])
        assert stirrer.set_stirrer_params(0) == 0.0
        assert _sent(ser) == ["30,0", "31"]

    def test_zero_rpm_takes_no_seconds(self):
        stirrer, ser = _linked_stirrer([])
        with pytest.raises(StirrerConfigError, match="non-zero rpm"):
            stirrer.set_stirrer_params(0, 30)
        assert _sent(ser) == []

    def test_timed_status_has_seconds_left(self):
        s = parse_status('OK:{"target":600,"setpoint":600,"rpm":612.0,'
                         '"duty":0.5,"stalled":0,"left_s":42}')
        assert s.seconds_left == 42

    @pytest.mark.parametrize("rpm", [50, 2500, -1])
    def test_out_of_range_rpm_rejected_before_sending(self, rpm):
        stirrer, ser = _linked_stirrer([])
        with pytest.raises(StirrerConfigError):
            stirrer.set_stirrer_params(rpm)
        assert _sent(ser) == []

    def test_seconds_must_be_positive(self):
        stirrer, _ = _linked_stirrer([])
        with pytest.raises(StirrerConfigError):
            stirrer.set_stirrer_params(600, 0)

    def test_connect_refuses_firmware_without_stir_commands(self, monkeypatch):
        stirrer = PawduinoStirrer(port="/dev/ttyACM0")
        link = PawduinoLink.acquire("/dev/ttyACM0")
        monkeypatch.setattr(link, "connect", lambda timeout=30.0: None)
        monkeypatch.setattr(link, "disconnect", lambda: None)

        from cubos.instruments.controllers.pawduino import PawduinoLinkCommandError

        def send(code, *args, timeout=30.0, expect=None):
            raise PawduinoLinkCommandError(f"Command {code} failed: ERR:Unknown command")

        monkeypatch.setattr(link, "send_command", send)
        with pytest.raises(StirrerConnectionError, match="stirrer firmware"):
            stirrer.connect()

    def test_offline_simulates(self):
        stirrer = PawduinoStirrer(offline=True)
        stirrer.connect()
        stirrer.set_stirrer_params(600, 30)
        assert stirrer.get_stirrer_params().running
        assert not stirrer.wait_until_stopped(40).running
        stirrer.disconnect()


class TestHighLevelCalls:
    """Alex's naming (#133): set_stirrer_params / get_stirrer_params wrap 30 / 31."""

    def test_interface_declares_both(self):
        abstract = StirrerInstrument.__abstractmethods__
        assert {"set_stirrer_params", "get_stirrer_params"} <= abstract

    def test_get_stirrer_params_returns_stirrer_params(self):
        assert isinstance(MockStirrer().get_stirrer_params(), StirrerParams)

    def test_stop_is_set_stirrer_params_zero(self):
        stirrer = MockStirrer()
        stirrer.set_stirrer_params(600)
        stirrer.stop()
        assert stirrer.actuation_log == ["set_stirrer_params 600", "set_stirrer_params 0"]
        assert not stirrer.get_stirrer_params().running


class TestStirCommand:
    def test_untimed_stir_does_not_block(self):
        stirrer = MockStirrer()
        stir(_context({"stirrer_1": stirrer}), instrument="stirrer_1", rpm=600)
        assert stirrer.actuation_log == ["set_stirrer_params 600"]
        assert stirrer.get_stirrer_params().running

    def test_timed_stir_blocks_by_default(self):
        stirrer = MockStirrer()
        stir(_context({"stirrer_1": stirrer}), instrument="stirrer_1", rpm=600, seconds=60)
        assert stirrer.actuation_log == ["set_stirrer_params 600 60s", "wait_until_stopped"]
        assert not stirrer.get_stirrer_params().running

    def test_timed_stir_without_wait(self):
        stirrer = MockStirrer()
        stir(_context({"stirrer_1": stirrer}), instrument="stirrer_1",
             rpm=600, seconds=90, wait=False)
        assert stirrer.actuation_log == ["set_stirrer_params 600 90s"]
        assert stirrer.get_stirrer_params().running

    def test_rpm_zero_stops(self):
        stirrer = MockStirrer()
        stirrer.set_stirrer_params(600)
        stir(_context({"stirrer_1": stirrer}), instrument="stirrer_1", rpm=0)
        assert stirrer.actuation_log[-1] == "set_stirrer_params 0"

    def test_wait_needs_seconds(self):
        with pytest.raises(ProtocolExecutionError, match="needs `seconds`"):
            stir(_context({"stirrer_1": MockStirrer()}), instrument="stirrer_1",
                 rpm=600, wait=True)

    def test_out_of_range_wrapped(self):
        with pytest.raises(ProtocolExecutionError, match="outside"):
            stir(_context({"stirrer_1": MockStirrer()}), instrument="stirrer_1", rpm=5000)

    def test_wrong_instrument_type(self):
        with pytest.raises(ProtocolExecutionError, match="not a StirrerInstrument"):
            stir(_context({"cam": MountOnlyCamera(offline=True)}), instrument="cam", rpm=600)

    def test_unknown_instrument(self):
        with pytest.raises(ProtocolExecutionError, match="No instrument"):
            stir(_context({}), instrument="stirrer_1", rpm=600)

    def test_summaries(self):
        assert "600 rpm" in stir_summary({"instrument": "s", "rpm": 600})
        assert "stop" in stir_summary({"instrument": "s", "rpm": 0})
        assert "no wait" in stir_summary({"instrument": "s", "rpm": 600,
                                          "seconds": 90, "wait": False})


class TestPlannerAndOffsetCalibration:
    """Head-geometry code that is newer than approach 1's first draft."""

    _BOX = {"offset": {"x": -5, "y": -5, "z": 0}, "size": {"x": 10, "y": 10, "z": 20}}

    def test_planner_scene_skips_deck_mounted(self):
        from types import SimpleNamespace

        from cubos.protocol_engine.routing import _build_scene_from_context

        context = SimpleNamespace(
            gantry_config=SimpleNamespace(working_volume=SimpleNamespace(
                x_min=0, x_max=300, y_min=0, y_max=200, z_min=0, z_max=120,
            )),
            deck=SimpleNamespace(labware={}, motion_planning={}),
            gantry=SimpleNamespace(
                instruments={"cam": MountOnlyCamera(offline=True), "stirrer_1": MockStirrer()},
                motion_envelopes={"cam": {"box": self._BOX}},   # none for the stirrer
            ),
        )
        scene = _build_scene_from_context(context)
        assert [tool.name for tool in scene.tool_envelopes] == ["cam"]

    def test_loader_rejects_motion_envelope_on_deck_instrument(self):
        from cubos.gantry.instrument_loader import build_instrumented_gantry

        with pytest.raises(ValueError, match="deck-mounted"):
            build_instrumented_gantry(
                {"stirrer_1": {"type": "stirrer", "vendor": "mock"}},
                None,
                motion_envelopes={"stirrer_1": {"box": self._BOX}},
            )

    @staticmethod
    def _offset_config():
        return {
            "instruments": {
                "pipette": {"type": "pipette", "vendor": "opentrons", "offset_x": 55,
                            "offset_y": 11, "depth": 0},
                "camera": {"type": "camera", "vendor": "mount_only", "offset_x": -40,
                           "offset_y": 10, "depth": -110},
                "stirrer_1": {"type": "stirrer", "vendor": "pawduino", "port": "/dev/ttyACM0"},
            },
        }

    def test_offset_calibration_needs_no_capture_for_deck_mounted(self):
        from cubos.gantry.offset_calibration import calibrate_instrument_offsets

        config = self._offset_config()
        captures = {
            "pipette": {"x": 100, "y": 50, "z": 20},
            "camera": {"x": 90, "y": 55, "z": 40, "stand_off_mm": 30},
        }
        result = calibrate_instrument_offsets(config, "pipette", captures)
        assert result["instruments"]["stirrer_1"] == config["instruments"]["stirrer_1"]
        assert result["instruments"]["camera"]["offset_x"] == 65

    def test_deck_mounted_cannot_be_offset_reference(self):
        from cubos.gantry.offset_calibration import calibrate_instrument_offsets

        with pytest.raises(ValueError, match="reference"):
            calibrate_instrument_offsets(
                self._offset_config(), "stirrer_1",
                {"pipette": {"x": 1, "y": 1, "z": 1}, "stirrer_1": {"x": 1, "y": 1, "z": 1}},
            )
