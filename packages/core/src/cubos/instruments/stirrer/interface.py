"""Generic magnetic stirrer interface.

A stirrer is **deck-mounted**: it sits under labware on the deck and never
rides on the gantry head. Its registry entry says ``mount: deck``, so the
head-geometry code (bounds and home-pose validation, calibration, motion
targets and planning) skips it, and its gantry YAML entry carries a driver
and a port but no ``offset_x``/``offset_y``/``depth``/``motion_envelope``.
Where it is on the deck, as an obstacle, belongs in the deck file.

Every vendor implements two high-level calls:

* :meth:`StirrerInstrument.set_stirrer_params` sets the target speed and,
  optionally, how long to stir (``rpm`` 0 stops);
* :meth:`StirrerInstrument.get_stirrer_params` reads back the target, the
  ramped setpoint, the measured speed, the drive duty, the stall flag and
  the time left.

On the PANDA Arduino these are firmware commands ``30`` and ``31``
(``vendors/pawduino.py``). :meth:`StirrerInstrument.stop` and
:meth:`StirrerInstrument.wait_until_stopped` are built on them.

Sequencing belongs to the ``stir`` protocol command. As a fail-safe,
``InstrumentedGantry.disconnect_instruments`` stops every stirrer at the end
of every run, the way it turns every light off.
"""

from __future__ import annotations

from abc import abstractmethod
from typing import Optional

from cubos.instruments.base_instrument import BaseInstrument
from cubos.instruments.stirrer.exceptions import StirrerConfigError
from cubos.instruments.stirrer.models import StirrerStatus


class StirrerInstrument(BaseInstrument):
    """Base class for magnetic stirrer implementations."""

    mount = "deck"

    #: Slowest and fastest non-zero speeds the vendor accepts, rpm.
    MIN_RPM: float = 0.0
    MAX_RPM: float = float("inf")

    def __init__(
        self,
        name: Optional[str] = None,
        offset_x: float = 0.0,
        offset_y: float = 0.0,
        depth: float = 0.0,
        offline: bool = False,
    ):
        super().__init__(
            name=name,
            offset_x=offset_x,
            offset_y=offset_y,
            depth=depth,
            offline=offline,
        )

    @abstractmethod
    def set_stirrer_params(self, rpm: float, seconds: Optional[float] = None) -> float:
        """Stir at *rpm*; with *seconds*, the stirrer stops itself after that long.

        ``rpm`` 0 stops (and takes no ``seconds``). Returns the target speed
        actually set (after the vendor's clamp; 0 when stopped).
        """

    @abstractmethod
    def get_stirrer_params(self) -> StirrerStatus:
        """Read the target, setpoint, measured speed, duty, stall flag and time left."""

    @abstractmethod
    def wait_until_stopped(self, timeout: float) -> StirrerStatus:
        """Block until a timed stir has ended (or *timeout* s pass).

        Raises :class:`StirrerTimeoutError` if it is still running then.
        """

    def stop(self) -> None:
        """Stop stirring: ``set_stirrer_params(0)``."""
        self.set_stirrer_params(0)

    def validate_stirrer_params(self, rpm: float, seconds: Optional[float] = None) -> None:
        """Shared range checks, so a bad step fails in ``--mock`` too."""
        try:
            rpm = float(rpm)
        except (TypeError, ValueError) as exc:
            raise StirrerConfigError(f"rpm must be a number, got {rpm!r}") from exc
        if rpm != rpm or rpm < 0:                     # NaN or negative
            raise StirrerConfigError(f"rpm must be >= 0, got {rpm!r}")
        if rpm > 0 and not (self.MIN_RPM <= rpm <= self.MAX_RPM):
            raise StirrerConfigError(
                f"rpm {rpm:g} is outside {self.name}'s range "
                f"{self.MIN_RPM:g}-{self.MAX_RPM:g} (0 stops)."
            )
        if seconds is not None:
            try:
                seconds = float(seconds)
            except (TypeError, ValueError) as exc:
                raise StirrerConfigError(
                    f"seconds must be a number, got {seconds!r}"
                ) from exc
            if not seconds > 0:
                raise StirrerConfigError(f"seconds must be > 0, got {seconds!r}")
            if rpm == 0:
                raise StirrerConfigError("seconds needs a non-zero rpm.")
