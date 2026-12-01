"""Compatibility facade for the split Hardware Validation Tool.

All implementations live in focused child modules.  Importing this module
remains supported for existing scripts and desktop shortcuts.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

if __package__ in {None, ""}:
    source_root = Path(__file__).resolve().parents[1]
    if str(source_root) not in sys.path:
        sys.path.insert(0, str(source_root))

from hw_validation.core.models import *
from hw_validation.gui.protocol_selector import ProtocolTabSwitcher
from hw_validation.analysis.plotting import WaveformPlotter
from hw_validation.instruments.tek_mso64 import LocalWaveformSource, TekMSO64, capture_scope_png
from hw_validation.analysis.i2c_timing import I2CDecoder, SignalCleaner, TimingAnalyzer
from hw_validation.run.protocols import *
from hw_validation.gui.waveform_viewer import WaveformViewer
from hw_validation.gui.dialogs import BMCSshConsole, CustomSpecDialog, ScriptRunner
from hw_validation.gui.application import HardwareValidationApp


def main() -> None:
    logging.basicConfig(
        filename="hw_validation_tool.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    HardwareValidationApp().mainloop()


if __name__ == "__main__":
    main()
