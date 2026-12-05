// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { parse } from "yaml";
import {
  DECK_MOUNTED_TYPES,
  headInstrumentNames,
  isDeckMountedType,
} from "../../../../src/components/gantry/instrumentMount";
import type { InstrumentConfig } from "../../../../src/types";

const REGISTRY = new URL("../../../../../../packages/core/src/cubos/instruments/registry.yaml", import.meta.url);

describe("instrumentMount", () => {
  it("matches every `mount: deck` type in the core instrument registry", () => {
    const registry = parse(readFileSync(REGISTRY, "utf8")) as { instruments: Record<string, { mount?: string }> };
    const deckTypes = Object.entries(registry.instruments)
      .filter(([, entry]) => entry.mount === "deck")
      .map(([type]) => type);
    expect([...DECK_MOUNTED_TYPES].sort()).toEqual(deckTypes.sort());
  });

  it("keeps head instruments, including lighting, in config order", () => {
    const instruments = {
      stirrer_1: { type: "stirrer", vendor: "pawduino", port: "/dev/ttyACM0" },
      pipette: { type: "pipette", vendor: "opentrons", offset_x: 0, offset_y: 0 },
      lights: { type: "lighting", vendor: "pawduino", offset_x: 0, offset_y: 0 },
    } as unknown as Record<string, InstrumentConfig>;
    expect(headInstrumentNames(instruments)).toEqual(["pipette", "lights"]);
    expect(headInstrumentNames(null)).toEqual([]);
    expect(isDeckMountedType("stirrer")).toBe(true);
    expect(isDeckMountedType("lighting")).toBe(false);
    expect(isDeckMountedType(undefined)).toBe(false);
  });
});
