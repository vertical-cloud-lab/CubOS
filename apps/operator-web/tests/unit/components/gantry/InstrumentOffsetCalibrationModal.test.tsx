import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import InstrumentOffsetCalibrationModal from "../../../../src/components/gantry/InstrumentOffsetCalibrationModal";
import { gantryApi } from "../../../../src/api/client";
import type { GantryConfig, GantryPosition, InstrumentConfig } from "../../../../src/types";

vi.mock("../../../../src/components/gantry/CameraPreview", () => ({ default: () => <div>Camera preview</div> }));

const config: GantryConfig = {
  serial_port: "/dev/offline", gantry_type: "cub_xl", origin_policy: "home_origin",
  cnc: { factory_z_travel_mm: 110 },
  working_volume: { x_min: -300, x_max: 0, y_min: -200, y_max: 0, z_min: -110, z_max: 0 },
  instruments: {
    stirrer_1: { type: "stirrer", vendor: "pawduino", port: "/dev/ttyACM0" } as unknown as InstrumentConfig,
    pipette: { type: "pipette", vendor: "sartorius", offset_x: 12, offset_y: -3, depth: -8 },
    camera: { type: "camera", vendor: "usb", offset_x: 0, offset_y: 0 },
    lights: { type: "lighting", vendor: "pawduino", offset_x: 0, offset_y: 0 },
  },
};
const position: GantryPosition = { x: -100, y: -50, z: -20, work_x: -100, work_y: -50, work_z: -20, connected: true, status: "Idle", calibration_active: false };
afterEach(() => vi.restoreAllMocks());

describe("offset-only calibration with a deck-mounted stirrer", () => {
  it("never lists, captures or previews the stirrer, and saves its entry as the API returned it", async () => {
    const user = userEvent.setup();
    const save = vi.fn<(filename: string, config: GantryConfig) => Promise<void>>(async () => undefined);
    const live = vi.spyOn(gantryApi, "getPosition").mockResolvedValue(position);
    const reviewed = structuredClone(config);
    reviewed.instruments.camera = { ...reviewed.instruments.camera, offset_x: 2, offset_y: -8, depth: 12 };
    const review = vi.spyOn(gantryApi, "previewInstrumentOffsets").mockResolvedValue(reviewed);
    render(<InstrumentOffsetCalibrationModal open gantry={{ filename: "hein.yaml", config }} position={position} onClose={() => undefined} onSaveCalibrated={save} />);
    const options = (label: string) => within(screen.getByLabelText(label)).getAllByRole("option").map(option => option.textContent);

    expect(options("Calibrated reference instrument")).toEqual(["pipette"]);
    expect(options("Instrument to record")).toEqual(["pipette", "camera"]);
    expect(screen.queryAllByText(/stirrer_1/)).toHaveLength(0);

    await user.click(screen.getByRole("checkbox", { name: /existing offsets and depth are calibrated/ }));
    await user.click(screen.getByRole("button", { name: "Record pipette at fixed mark" }));
    await screen.findByText(/pipette: recorded/);
    await user.selectOptions(screen.getByLabelText("Instrument to record"), "camera");
    await user.type(screen.getByLabelText("Camera stand-off from fixed mark (mm)"), "30");
    live.mockResolvedValue({ ...position, work_x: -90, work_y: -55, work_z: -10 });
    await user.click(screen.getByRole("button", { name: "Record camera at fixed mark" }));
    await screen.findByText(/camera: recorded/);
    await user.click(screen.getByRole("button", { name: "Review offsets" }));

    expect(review).toHaveBeenCalledWith({ config, reference_instrument: "pipette", captures: {
      pipette: { x: -100, y: -50, z: -20, tip_length_mm: 0 },
      camera: { x: -90, y: -55, z: -10, tip_length_mm: 0, stand_off_mm: 30 },
    } });
    const rows = (await screen.findAllByRole("row")).slice(1).map(row => within(row).getAllByRole("cell")[0].textContent);
    expect(rows).toEqual(["pipette (preserved)", "camera", "lights"]);
    await user.click(screen.getByRole("button", { name: "Save instrument offsets" }));
    expect(save).toHaveBeenCalledWith("hein_offsets.yaml", reviewed);
  });
});
