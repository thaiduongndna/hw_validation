"""Application entry point and composition root."""

import logging

from ..gui.application import HardwareValidationApp


def main() -> None:
    logging.basicConfig(
        filename="hw_validation_tool.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    HardwareValidationApp().mainloop()


__all__ = ("HardwareValidationApp", "main")
