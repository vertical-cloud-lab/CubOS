"""Offline mock stirrer vendor for dry runs and tests."""

from __future__ import annotations

from typing import List, Optional

from cubos.instruments.stirrer.interface import StirrerInstrument
from cubos.instruments.stirrer.models import StirrerParams
from cubos.instruments.stirrer.vendors._sim import SimulatedStirrer


class MockStirrer(StirrerInstrument):
    """Deterministic in-memory stirrer. ``actuation_log`` records every call."""

    MIN_RPM = 100.0
    MAX_RPM = 2000.0

    def __init__(
        self,
        *,
        name: Optional[str] = None,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
        depth: float = 0.0,
        offline: bool = True,
        **kwargs,
    ):
        super().__init__(
            name=name, offset_x=offset_x, offset_y=offset_y,
            depth=depth, offline=offline,
        )
        self._sim = SimulatedStirrer()
        self.actuation_log: List[str] = []

    def connect(self) -> None:
        self._sim.stop()
        self.logger.info("MockStirrer connected (offline)")

    def disconnect(self) -> None:
        self._sim.stop()
        self.logger.info("MockStirrer disconnected (offline)")

    def health_check(self) -> bool:
        return True

    def set_stirrer_params(self, rpm: float, seconds: Optional[float] = None) -> float:
        self.validate_stirrer_params(rpm, seconds)
        entry = f"set_stirrer_params {float(rpm):g}"
        if seconds is not None:
            entry += f" {float(seconds):g}s"
        self.actuation_log.append(entry)
        return self._sim.set(float(rpm), float(seconds) if seconds is not None else None)

    def get_stirrer_params(self) -> StirrerParams:
        return self._sim.status()

    def wait_until_stopped(self, timeout: float) -> StirrerParams:
        self.actuation_log.append("wait_until_stopped")
        self._sim.finish_timed_run()
        return self._sim.status()
