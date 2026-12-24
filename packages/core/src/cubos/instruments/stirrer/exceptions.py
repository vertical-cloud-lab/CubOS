"""Stirrer instrument exceptions."""

from cubos.instruments.base_instrument import InstrumentError


class StirrerError(InstrumentError):
    """Base exception for stirrer instrument errors."""


class StirrerConfigError(StirrerError):
    """Invalid stirrer configuration or an out-of-range speed or duration."""


class StirrerConnectionError(StirrerError):
    """The stirrer's controller could not be reached, or lacks stir commands."""


class StirrerCommandError(StirrerError):
    """A stirrer command failed at the hardware."""


class StirrerTimeoutError(StirrerError):
    """A stirrer command, or a wait for a timed stir to end, timed out."""
