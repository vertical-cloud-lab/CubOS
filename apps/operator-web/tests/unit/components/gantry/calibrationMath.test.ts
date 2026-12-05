import { describe, expect, it } from "vitest";
import { buildCalibratedConfig } from "../../../../src/components/gantry/calibrationMath";
import type { GantryConfig, InstrumentConfig } from "../../../../src/types";

function stirrer(): InstrumentConfig {
  return { type: "stirrer", vendor: "pawduino", port: "/dev/ttyACM0" } as unknown as InstrumentConfig;
}

function gantryConfig(instruments: Record<string, InstrumentConfig>): GantryConfig {
  return {
    serial_port: "/dev/ttyUSB0",
    gantry_type: "cub_xl",
    cnc: { factory_z_travel_mm: 110, calibration_block_height_mm: 35, y_axis_motion: "head", safe_z: 110 },
    working_volume: { x_min: 0, x_max: 300, y_min: 0, y_max: 200, z_min: 0, z_max: 110 },
    grbl_settings: { max_travel_z: 110 },
    instruments,
  };
}

const measured = {
  measuredVolume: { x: 398.5, y: 299.25, z: 96.75 },
  zMin: 0,
  zMax: 110,
  maxTravel: { x: 398.5, y: 299.25, z: 110 },
};

describe("buildCalibratedConfig with a deck-mounted stirrer", () => {
  it("leaves the stirrer entry untouched in multi-instrument mode, even if handed a position for it", () => {
    const config = gantryConfig({
      stirrer_1: stirrer(),
      asmi: { type: "asmi", vendor: "vernier", offset_x: 0, offset_y: 0, depth: 0 },
      pipette: { type: "pipette", vendor: "opentrons", offset_x: 0, offset_y: 0, depth: 0 },
    });

    const calibrated = buildCalibratedConfig({
      config,
      ...measured,
      isMulti: true,
      instruments: ["stirrer_1", "asmi", "pipette"],
      instrumentPositions: {
        stirrer_1: { x: 150, y: 80, z: 40 },
        asmi: { x: 199, y: 149.5, z: 12.5 },
        pipette: { x: 205, y: 151, z: 30.5 },
      },
      referenceInstrument: "asmi",
      lowestInstrument: "asmi",
    });

    expect(calibrated.instruments.stirrer_1).toStrictEqual(stirrer());
    expect(calibrated.instruments.pipette).toMatchObject({ offset_x: -6, offset_y: -1.5, depth: 18 });
  });

  it("takes the single-instrument path for one pipette plus a stirrer, as for the pipette alone", () => {
    const pipette = (): InstrumentConfig => ({ type: "pipette", vendor: "opentrons", offset_x: 0, offset_y: 0, depth: 0 });
    const single = {
      ...measured,
      isMulti: false,
      instrumentPositions: {},
      referenceInstrument: "pipette",
      lowestInstrument: "pipette",
      tipLengths: { pipette: 70 },
    };

    const withStirrer = buildCalibratedConfig({
      ...single,
      config: gantryConfig({ stirrer_1: stirrer(), pipette: pipette() }),
      instruments: ["stirrer_1", "pipette"],
    });
    const pipetteOnly = buildCalibratedConfig({
      ...single,
      config: gantryConfig({ pipette: pipette() }),
      instruments: ["pipette"],
    });

    expect(withStirrer.instruments.pipette.depth).toBe(-70);
    expect(withStirrer.instruments.stirrer_1).toStrictEqual(stirrer());
    const headOnly = structuredClone(withStirrer);
    delete headOnly.instruments.stirrer_1;
    expect(headOnly).toStrictEqual(pipetteOnly);
  });
});
