import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import CalibrationWizard from "../../../../src/components/gantry/CalibrationWizard";
import type { GantryConfig, GantryPosition, InstrumentConfig } from "../../../../src/types";

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

function stirrer(): InstrumentConfig {
  return { type: "stirrer", vendor: "pawduino", port: "/dev/ttyACM0" } as unknown as InstrumentConfig;
}

function gantryConfig(instruments: Record<string, InstrumentConfig>): GantryConfig {
  return {
    serial_port: "/dev/ttyUSB0",
    gantry_type: "cub_xl",
    cnc: { factory_z_travel_mm: 110, calibration_block_height_mm: 35, y_axis_motion: "head", safe_z: 110 },
    working_volume: { x_min: 0, x_max: 400, y_min: 0, y_max: 300, z_min: 0, z_max: 110 },
    grbl_settings: {},
    instruments,
  };
}

function position(): GantryPosition {
  return { x: 0, y: 0, z: 20, work_x: 0, work_y: 0, work_z: 20, status: "Idle", connected: true, calibration_active: false };
}

function installFetch(touchZ: number[]) {
  let positionReads = 0;
  vi.stubGlobal("fetch", vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url, "http://localhost");
    if (url.pathname === "/api/v1/gantry/calibration/prepare-origin") {
      return jsonResponse({ ...position(), z: 110, work_z: 110 });
    }
    if (url.pathname === "/api/v1/gantry/calibration/home-and-center" && init?.method === "POST") {
      return jsonResponse({ xy_bounds: { x: 400, y: 300, z: 110 }, position: { x: 200, y: 150, z: 110 } });
    }
    if (url.pathname === "/api/v1/gantry/position") {
      const z = touchZ[Math.min(positionReads++, touchZ.length - 1)];
      return jsonResponse({ ...position(), z, work_z: z });
    }
    if (url.pathname === "/api/v1/gantry/work-coordinates" && init?.method === "POST") {
      return jsonResponse({ ...position(), x: 199, y: 149.5, z: 35, work_x: 199, work_y: 149.5, work_z: 35 });
    }
    if (url.pathname === "/api/v1/gantry/calibration/finalize-origin" && init?.method === "POST") {
      return jsonResponse({
        origin_policy: "deck_origin", safe_z: 76,
        working_volume: { x_min: 0, x_max: 400, y_min: 0, y_max: 300, z_min: 0, z_max: 88 },
        position: { x: 400, y: 300, z: 88 }, measured_volume: { x: 400, y: 300, z: 88 },
        z_calibration: { block_height: 35, z_min: 0, z_max: 88 }, max_travel: { x: 401, y: 301, z: 89 },
      });
    }
    return jsonResponse(position());
  }));
}

function renderWizard(config: GantryConfig) {
  const onSaveCalibrated = vi.fn<(filename: string, config: GantryConfig) => Promise<void>>(async () => undefined);
  render(<CalibrationWizard open onClose={() => undefined} gantry={{ filename: "stir.yaml", config }}
    position={position()} onSaveCalibrated={onSaveCalibrated} />);
  return onSaveCalibrated;
}

describe("CalibrationWizard with a deck-mounted stirrer", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("takes the single-instrument path for one pipette plus a stirrer and saves the pipette's tip as depth", async () => {
    const user = userEvent.setup();
    installFetch([62]);
    const onSaveCalibrated = renderWizard(gantryConfig({
      stirrer_1: stirrer(),
      pipette: { type: "pipette", vendor: "opentrons", offset_x: 0, offset_y: 0, depth: 0 },
    }));

    expect(screen.queryByLabelText("Leftmost instrument")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(await screen.findByRole("button", { name: "Home gantry" }));
    await user.click(await screen.findByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Set Origin")).toBeInTheDocument();
    expect(screen.getByLabelText("Tip attached")).toBeChecked();
    await user.type(screen.getByLabelText("Measured length (mm)"), "70");
    await user.click(screen.getByRole("button", { name: "Set origin" }));
    await user.click(await screen.findByRole("button", { name: "Save" }));

    await waitFor(() => expect(onSaveCalibrated).toHaveBeenCalled());
    const saved = onSaveCalibrated.mock.calls[0][1];
    expect(saved.instruments.pipette.depth).toBe(-70);
    expect(saved.instruments.stirrer_1).toStrictEqual(stirrer());
  });

  it("never offers the stirrer as leftmost or lowest instrument and never asks to record it", async () => {
    const user = userEvent.setup();
    installFetch([75, 52.5]);
    const onSaveCalibrated = renderWizard(gantryConfig({
      stirrer_1: stirrer(),
      asmi: { type: "asmi", vendor: "vernier", offset_x: 0, offset_y: 0, depth: 0 },
      pipette: { type: "pipette", vendor: "opentrons", offset_x: 0, offset_y: 0, depth: 0 },
    }));
    const options = (label: string) => within(screen.getByLabelText(label)).getAllByRole("option").map((option) => option.textContent);

    expect(options("Leftmost instrument")).toEqual(["asmi", "pipette"]);
    expect(options("Lowest instrument")).toEqual(["asmi", "pipette"]);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(await screen.findByRole("button", { name: "Home gantry" }));
    await user.click(await screen.findByRole("button", { name: "Set XY origin and continue" }));
    await user.click(await screen.findByRole("button", { name: "Continue" }));
    await user.click(await screen.findByRole("button", { name: "Set Z reference with asmi and continue" }));

    expect(await screen.findByText("Record Instruments")).toBeInTheDocument();
    expect(screen.queryAllByText(/stirrer_1/)).toHaveLength(0);
    await user.click(screen.getByLabelText("Tip attached"));
    await user.click(screen.getByRole("button", { name: "Record pipette" }));
    await user.click(await screen.findByRole("button", { name: "Save" }));

    await waitFor(() => expect(onSaveCalibrated).toHaveBeenCalled());
    const saved = onSaveCalibrated.mock.calls[0][1];
    expect(saved.instruments.stirrer_1).toStrictEqual(stirrer());
    expect(saved.instruments.pipette).toMatchObject({ offset_x: 199, offset_y: 149.5, depth: 17.5 });
  });
});
