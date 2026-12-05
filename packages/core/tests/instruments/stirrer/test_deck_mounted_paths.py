"""Head-geometry code skips deck-mounted instruments and keeps everything else."""

from __future__ import annotations

from textwrap import dedent

import pytest

from cubos.deck.deck import Deck
from cubos.deck.labware.labware import Coordinate3D
from cubos.deck.labware.vial import Vial
from cubos.gantry.gantry_config import GantryConfig, GantryType, WorkingVolume
from cubos.gantry.instrument_mount import InstrumentedGantry
from cubos.gantry.offset_calibration import calibrate_instrument_offsets
from cubos.instruments import registry as registry_module
from cubos.instruments.camera.vendors.mount_only import MountOnlyCamera
from cubos.instruments.stirrer.vendors.mock import MockStirrer
from cubos.protocol_engine.protocol import Protocol, ProtocolStep
from cubos.protocol_engine.setup_validator import run_setup_validation
from cubos.tools import calibrate_gantry
from cubos.tools.calibration import multi_instrument_calibration
from cubos.validation.bounds import validate_gantry_positions
from cubos.validation.protocol_semantics import validate_protocol_semantics

UNKNOWN_TYPE = "not_a_registered_type"

STIRRER_YAML = """\
  stirrer_1:
    type: stirrer
    vendor: pawduino
    port: /dev/ttyACM0
"""


def _write(path, text):
    path.write_text(dedent(text), encoding="utf-8")
    return path


def _gantry_config(*, x_max, y_max, z_max):
    return GantryConfig(
        serial_port="/dev/ttyUSB0",
        gantry_type=GantryType.CUB_XL,
        factory_z_travel_mm=z_max,
        working_volume=WorkingVolume(
            x_min=0.0, x_max=x_max, y_min=0.0, y_max=y_max, z_min=0.0, z_max=z_max,
        ),
    )


class TestRegistryMount:
    @staticmethod
    def _use_overlay(tmp_path, monkeypatch, mount):
        overlay = _write(tmp_path / "registry.yaml", f"""\
            instruments:
              hotplate:
                interface: cubos.instruments.stirrer.interface.StirrerInstrument
                mount: {mount}
                vendors:
                  mock:
                    module: cubos.instruments.stirrer.vendors.mock
                    class_name: MockStirrer
            """)
        monkeypatch.setenv("CUBOS_INSTRUMENT_REGISTRY_PATHS", str(overlay))
        monkeypatch.setattr(registry_module, "_entry_point_registries", lambda: [])
        monkeypatch.setattr(registry_module, "_cache", None)

    def test_overlay_with_an_invalid_mount_is_rejected(self, tmp_path, monkeypatch):
        self._use_overlay(tmp_path, monkeypatch, "ceiling")
        expected = r"'hotplate' has invalid mount 'ceiling'.*\['deck', 'head'\]"
        with pytest.raises(ValueError, match=expected):
            registry_module.load_registry()

    @pytest.mark.parametrize("mount", ["deck", "head"])
    def test_overlay_type_can_declare_its_mount(self, tmp_path, monkeypatch, mount):
        self._use_overlay(tmp_path, monkeypatch, mount)
        assert registry_module.get_mount("hotplate") == mount
        assert registry_module.is_deck_mounted("hotplate") is (mount == "deck")


class TestOffsetCalibration:
    @staticmethod
    def _config(probe_type):
        probe = {"vendor": "acme", "offset_x": 0, "offset_y": 0}
        if probe_type is not None:
            probe["type"] = probe_type
        return {
            "instruments": {
                "pipette": {"type": "pipette", "vendor": "opentrons", "offset_x": 55,
                            "offset_y": 11, "depth": 0},
                "probe": probe,
                "stirrer_1": {"type": "stirrer", "vendor": "pawduino", "port": "/dev/ttyACM0"},
            },
        }

    @pytest.mark.parametrize("probe_type", [None, UNKNOWN_TYPE])
    def test_untyped_or_unknown_instrument_still_needs_a_capture(self, probe_type):
        config = self._config(probe_type)
        pipette_capture = {"x": 100, "y": 50, "z": 20}
        with pytest.raises(ValueError, match="Record every contact instrument"):
            calibrate_instrument_offsets(config, "pipette", {"pipette": pipette_capture})

        result = calibrate_instrument_offsets(config, "pipette", {
            "pipette": pipette_capture,
            "probe": {"x": 90, "y": 55, "z": 25},
        })
        probe = result["instruments"]["probe"]
        assert (probe["offset_x"], probe["offset_y"], probe["depth"]) == (65, 6, 5)
        assert result["instruments"]["stirrer_1"] == config["instruments"]["stirrer_1"]


class TestCalibrateGantryRouting:
    @staticmethod
    def _run(tmp_path, monkeypatch, instruments_yaml):
        gantry = _write(tmp_path / "gantry.yaml", """\
            serial_port: /dev/ttyUSB0
            cnc:
              factory_z_travel_mm: 100.0
              y_axis_motion: head
            working_volume:
              x_min: 0.0
              x_max: 400.0
              y_min: 0.0
              y_max: 300.0
              z_min: 0.0
              z_max: 100.0
            instruments:
            """)
        with gantry.open("a", encoding="utf-8") as handle:
            handle.write(instruments_yaml)
        calls = []
        monkeypatch.setattr(calibrate_gantry, "run_calibration",
                            lambda *args, **kwargs: calls.append(("single", kwargs)) or "single")
        monkeypatch.setattr(calibrate_gantry, "run_multi_instrument_calibration",
                            lambda *args, **kwargs: calls.append(("multi", kwargs)) or "multi")
        messages = []
        result = calibrate_gantry.run_auto_calibration(
            gantry,
            output_gantry_path=tmp_path / "calibrated.yaml",
            output=messages.append,
            input_reader=lambda prompt: "",
        )
        return result, calls, messages

    def test_stirrer_is_not_counted_as_a_mounted_instrument(self, tmp_path, monkeypatch):
        result, calls, messages = self._run(
            tmp_path, monkeypatch,
            "  asmi:\n    type: asmi\n    vendor: vernier\n" + STIRRER_YAML,
        )
        assert result == "single"
        assert calls[0][1]["instrument_name"] == "asmi"
        assert "Detected instruments:    1" in messages
        assert not any("stirrer_1" in message for message in messages)

    def test_unknown_type_is_kept_for_validation_to_report(self, tmp_path, monkeypatch):
        result, calls, messages = self._run(
            tmp_path, monkeypatch,
            "  asmi:\n    type: asmi\n    vendor: vernier\n"
            f"  sprayer:\n    type: {UNKNOWN_TYPE}\n    vendor: acme\n",
        )
        assert result == "multi"
        assert [name for name, _ in calls] == ["multi"]
        assert f"  2. sprayer ({UNKNOWN_TYPE})" in messages


class TestMultiInstrumentCalibration:
    def test_instrument_names_skip_only_deck_mounted_entries(self):
        raw_config = {
            "instruments": {
                "probe": {"type": "asmi", "vendor": "vernier"},
                "stirrer_1": {"type": "stirrer", "vendor": "pawduino"},
                "untyped": {"vendor": "acme"},
                "mystery": {"type": UNKNOWN_TYPE},
                "scalar": "not a mapping",
            },
        }
        assert multi_instrument_calibration._instrument_names(raw_config) == (
            "probe", "untyped", "mystery", "scalar",
        )

    def test_dry_run_never_offers_the_stirrer(self, tmp_path):
        gantry = _write(tmp_path / "gantry.yaml", """\
            serial_port: /dev/ttyUSB0
            gantry_type: cub_xl
            cnc:
              factory_z_travel_mm: 100.0
              calibration_block_height_mm: 12.5
              y_axis_motion: head
            working_volume:
              x_min: 0.0
              x_max: 400.0
              y_min: 0.0
              y_max: 300.0
              z_min: 0.0
              z_max: 100.0
            instruments:
              left_probe:
                type: asmi
                vendor: vernier
                offline: true
              stirrer_1:
                type: stirrer
                vendor: pawduino
                port: /dev/ttyACM0
              camera:
                type: uv_curing
                vendor: excelitas
                offline: true
            """)
        answers = iter(["1", "y"])
        messages = []
        result = multi_instrument_calibration.run_multi_instrument_calibration(
            gantry,
            dry_run=True,
            output=messages.append,
            input_reader=lambda prompt: next(answers),
        )
        assert result is None
        assert "  1. left_probe (asmi)" in messages
        assert "  2. camera (uv_curing)" in messages
        assert not any("stirrer_1" in message for message in messages)


class TestValidation:
    def test_setup_validation_lists_the_stirrer_as_deck_mounted(self, tmp_path):
        gantry = _write(tmp_path / "gantry.yaml", """\
            serial_port: /dev/ttyUSB0
            gantry_type: cub_xl
            cnc:
              factory_z_travel_mm: 90.0
            working_volume:
              x_min: 0.0
              x_max: 300.0
              y_min: 0.0
              y_max: 200.0
              z_min: 0.0
              z_max: 80.0
            instruments:
              pipette:
                type: pipette
                vendor: opentrons
                offset_x: 5.0
                offset_y: 0.0
                depth: 0.0
            """)
        with gantry.open("a", encoding="utf-8") as handle:
            handle.write(STIRRER_YAML)
        deck = _write(tmp_path / "deck.yaml", "labware: {}\n")
        protocol = _write(tmp_path / "protocol.yaml", """\
            protocol:
              - home:
              - stir:
                  instrument: stirrer_1
                  rpm: 600
                  seconds: 30
            """)

        result = run_setup_validation(gantry, deck, protocol)

        assert result.passed is True, result.output
        lines = result.output.splitlines()
        assert "    stirrer_1: deck-mounted (no head offsets)" in lines
        assert "    pipette: offset=(5.0, 0.0), depth=0.0" in lines

    def test_gantry_positions_ignore_deck_mounted_offsets(self):
        gantry = _gantry_config(x_max=300.0, y_max=200.0, z_max=80.0)
        deck = Deck({
            "vial_1": Vial(
                name="vial_1", model_name="standard_vial", height=66.75, diameter=28.0,
                location=Coordinate3D(x=30.0, y=40.0, z=20.0),
                capacity_ul=1500.0, working_volume_ul=1200.0,
            ),
        })
        instrumented = InstrumentedGantry(controller=None, instruments={
            "stirrer_1": MockStirrer(offset_x=-500.0),
            "head_twin": MountOnlyCamera(offset_x=-500.0),
        })

        violations = validate_gantry_positions(gantry, deck, instrumented)

        assert violations
        assert {violation.instrument_name for violation in violations} == {"head_twin"}

    def test_home_pose_check_skips_deck_mounted_instruments(self):
        gantry = _gantry_config(x_max=400.0, y_max=300.0, z_max=80.0)
        instrumented = InstrumentedGantry(controller=None, instruments={
            "stirrer_1": MockStirrer(offset_x=100.0),
            "head_twin": MountOnlyCamera(offset_x=100.0),
        })
        protocol = Protocol([
            ProtocolStep(index=0, command_name="home", handler=lambda *a, **k: None, args={}),
        ])

        violations = validate_protocol_semantics(protocol, instrumented, Deck({}), gantry)

        messages = [violation.message for violation in violations]
        assert any("home pose" in message and "'head_twin'" in message for message in messages)
        assert not any("stirrer_1" in message for message in messages)
