import type { InstrumentConfig } from "../../types";

// Mirrors `mount: deck` in packages/core/src/cubos/instruments/registry.yaml.
export const DECK_MOUNTED_TYPES: ReadonlySet<string> = new Set(["stirrer"]);

export function isDeckMountedType(type: string | undefined): boolean {
  return type != null && DECK_MOUNTED_TYPES.has(type);
}

export function headInstrumentNames(instruments: Record<string, InstrumentConfig> | null | undefined): string[] {
  return Object.entries(instruments ?? {})
    .filter(([, entry]) => !isDeckMountedType(entry?.type))
    .map(([name]) => name);
}
