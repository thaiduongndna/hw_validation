from .dependencies import *
from functools import cached_property

LOG = logging.getLogger("i2c_measurement")
# This source is loaded both from ``backup/`` and from the split
# ``src/hw_validation/core/`` package.  Those locations have different
# depths, so derive the project root from the shipped script rather than a
# fixed ``parents[n]`` index.
PROJECT_ROOT = next(
    (parent for parent in Path(__file__).resolve().parents
     if (parent / "scripts" / "bmc_i2cget.py").is_file()),
    Path(__file__).resolve().parents[1],
)
DEFAULT_SCRIPT_PATH = PROJECT_ROOT / "scripts" / "bmc_i2cget.py"
DEFAULT_WAVEFORM_DIRECTORY = PROJECT_ROOT / "resources" / "sample_waveforms"
GLITCH_SECONDS = 50e-9                 # UM10204 tSP maximum
# Protocols other than I²C do not share the UM10204 tSP rule.  This explicit
# value preserves every resolved logic run while retaining hysteresis.
NO_GLITCH_FILTER_SECONDS = 0.0
SCOPE_TIMEOUT_MS = 60_000
SCOPE_TRANSFER_CHUNK_BYTES = 4 * 1024 * 1024
# Cursor positioning is a write-only SCPI operation and should return almost
# immediately.  A much shorter limit prevents one unavailable scope command
# from making the measurement worker appear frozen.  Hardcopy rendering can
# take longer, but must still have a bounded wait.
SCOPE_CURSOR_TIMEOUT_MS = 5_000
SCOPE_HARDCOPY_TIMEOUT_MS = 10_000
COMMON_VDD_VOLTS = (1.0, 1.2, 1.5, 1.8, 2.5, 3.3, 5.0)
# Baseline captured from the MSO64B at 10.39.64.100.  This is the approved
# stacked I²C layout.  It uses 100 kHz / 3.3 V as a visual reference only;
# frequency, VDD, vertical scale, trigger level, and time/div are derived
# anew from every frame by the auto-configurer below.
I2C_100KHZ_SCOPE_RULE = {
    "view_style": "STACKED",
    "record_length": 2_000_000,
    "time_per_div": 64e-6,
    "delay_time": 242.3314e-6,
    "delay_position": 50.0,
    "horizontal_position": 50.0,
    "trigger_source": "CH1",
    "trigger_slope": "FALL",
    # Trigger at the centre of a ground-referenced digital swing.  The value
    # is multiplied by the measured CH1 VDD below, never by screen offset.
    "trigger_level_ratio": .5,
    "channel_scale": .6,
    "channel_positions": {"CH1": -2.52, "CH2": -2.14, "CH3": -2.16, "CH4": -2.06},
    "channel_offset": 0.0,
}
I2C_DISCOVERY_TRIGGER_LEVEL = .2  # V; permissive first capture before VDD is known


@dataclass(frozen=True)
class I2CSpec:
    name: str
    max_khz: float
    t_low_min: float
    t_high_min: float
    t_su_sta_min: float
    t_hd_sta_min: float
    t_su_sto_min: float
    t_hd_dat_min: float
    t_su_dat_min: float
    t_r_max: float
    t_f_max: float


# UM10204 Rev. 7.0, Tables 10 and 11. Values are in SI units.
I2C_SPECS = {
    "Standard mode (Sm, 100 kHz)": I2CSpec("Sm", 100, 4.7e-6, 4.0e-6, 4.7e-6, 4.0e-6, 4.0e-6, 0.0, 250e-9, 1000e-9, 300e-9),
    "Fast mode (Fm, 400 kHz)": I2CSpec("Fm", 400, 1.3e-6, 0.6e-6, 0.6e-6, 0.6e-6, 0.6e-6, 0.0, 100e-9, 300e-9, 300e-9),
    "Fast-mode Plus (Fm+, 1 MHz)": I2CSpec("Fm+", 1000, 0.5e-6, 0.26e-6, 0.26e-6, 0.26e-6, 0.26e-6, 0.0, 50e-9, 120e-9, 120e-9),
    "High-speed mode (Hs, 3.4 MHz)": I2CSpec("Hs", 3400, 0.16e-6, 0.06e-6, 0.16e-6, 0.16e-6, 0.16e-6, 0.0, 10e-9, 80e-9, 80e-9),
}

# Automatic report selection is intentionally limited to the three rates the
# measurement report supports. Hs remains available in the table for future
# extension but is not selected by this GUI.
AUTO_I2C_SPECS = (
    I2C_SPECS["Standard mode (Sm, 100 kHz)"],
    I2C_SPECS["Fast mode (Fm, 400 kHz)"],
    I2C_SPECS["Fast-mode Plus (Fm+, 1 MHz)"],
)

# Values entered in the custom-spec table use the same units shown in Excel.
CUSTOM_SPEC_FIELDS = (
    ("frequency", "Frequency", "kHz"), ("high", "High Time", "µs"),
    ("low", "Low Time", "µs"), ("overshoot", "Overshoot", "V"),
    ("rise_ringback", "Rising Ringback", "V"), ("undershoot", "Undershoot", "V"),
    ("fall_ringback", "Falling Ringback", "V"), ("rise", "Rise Time", "ns"),
    ("fall", "Fall Time", "ns"), ("su_sta", "tSU:STA", "µs"),
    ("hd_sta", "tHD:STA", "µs"), ("su_sto", "tSU:STO", "µs"),
    ("hd_dat", "tHD:DAT", "ns"), ("su_dat", "tSU:DAT", "ns"),
)
CUSTOM_SPEC_OPERATORS = {
    "frequency": "<=", "high": ">=", "low": ">=", "overshoot": "<=",
    "rise_ringback": ">=", "undershoot": ">=", "fall_ringback": "<=",
    "rise": "<=", "fall": "<=", "su_sta": ">=", "hd_sta": ">=",
    "su_sto": ">=", "hd_dat": ">=", "su_dat": ">=",
}

# I3C report values use the units visible in I3C_measurement.xlsx.  The
# dialog accepts values only; each comparison direction is fixed by Table
# 49/50 semantics and is shown in the report header.
I3C_CUSTOM_SPEC_FIELDS = (
    ("frequency", "Frequency", "MHz"), ("high", "High Time", "ns"),
    ("low", "Low Time", "ns"), ("overshoot", "Overshoot", "V"),
    ("rise_ringback", "Rising Ringback", "V"), ("undershoot", "Undershoot", "V"),
    ("fall_ringback", "Falling Ringback", "V"), ("rise", "Rise Time", "ns"),
    ("fall", "Fall Time", "ns"), ("su_sta", "tSU:STA", "ns"),
    ("hd_sta", "tHD:STA", "ns"), ("su_sto", "tSU:STO", "ns"),
    ("hd_dat", "tHD:DAT", "ns"), ("su_dat", "tSU:DAT", "ns"),
    ("slpr", "tSLPR", "ns"), ("vslpr", "VSLPR_PK2PK", "mV"),
)
I3C_CUSTOM_SPEC_OPERATORS = {
    "frequency": "<=", "high": ">=", "low": ">=", "overshoot": "<=",
    "rise_ringback": ">=", "undershoot": ">=", "fall_ringback": "<=",
    "rise": "<=", "fall": "<=", "su_sta": ">=", "hd_sta": ">=", "su_sto": ">=",
    "hd_dat": ">=", "su_dat": ">=", "slpr": "<=", "vslpr": "<=",
}

SPI_CUSTOM_SPEC_FIELDS = (
    ("frequency", "Clock frequency", "MHz"), ("high", "Clock high time", "ns"),
    ("low", "Clock low time", "ns"), ("rise_ringback", "Rising Ringback", "V"),
    ("fall_ringback", "Falling Ringback", "V"), ("overshoot", "Overshoot", "V"),
    ("undershoot", "Undershoot", "V"), ("rise_slew", "Clock rise slew", "V/ns"),
    ("fall_slew", "Clock fall slew", "V/ns"), ("cs_setup", "CS setup time", "ns"),
    ("cs_hold", "CS hold time", "ns"), ("data_setup", "Data setup time", "ns"),
    ("data_hold", "Data hold time", "ns"),
)
SPI_CUSTOM_SPEC_OPERATORS = {
    "frequency": "<=", "high": ">=", "low": ">=", "rise_ringback": ">=",
    "fall_ringback": "<=", "overshoot": "<=", "undershoot": ">=", "rise_slew": ">=",
    "fall_slew": ">=", "cs_setup": ">=", "cs_hold": ">=", "data_setup": ">=", "data_hold": ">=",
}
JTAG_CUSTOM_SPEC_FIELDS = (("frequency", "TCK frequency", "MHz"), ("overshoot", "Overshoot", "V"), ("rise_ringback", "Rising Ringback", "V"), ("undershoot", "Undershoot", "V"), ("fall_ringback", "Falling Ringback", "V"), ("tdi_setup", "TDI setup", "ns"), ("tms_setup", "TMS setup", "ns"), ("hold", "Hold time", "ns"))
JTAG_CUSTOM_SPEC_OPERATORS = {"frequency": "<=", "overshoot": "<=", "rise_ringback": ">=", "undershoot": ">=", "fall_ringback": "<=", "tdi_setup": ">=", "tms_setup": ">=", "hold": ">="}
UART_CUSTOM_SPEC_FIELDS = (("overshoot", "VIHmax", "V"), ("rise_ringback", "VIHmin", "V"), ("fall_ringback", "VILmax", "V"), ("undershoot", "VILmin", "V"))
UART_CUSTOM_SPEC_OPERATORS = {"overshoot": "<=", "rise_ringback": ">=", "fall_ringback": "<=", "undershoot": ">="}
VGA_CUSTOM_SPEC_FIELDS = (("vhigh_min", "Vhigh min", "V"), ("vhigh_max", "Vhigh max", "V"), ("vlow_min", "Vlow min", "V"), ("vlow_max", "Vlow max", "V"), ("vmax", "Vmax", "V"), ("vmin", "Vmin", "V"), ("rise", "Rise time max", "ns"), ("fall", "Fall time max", "ns"), ("skew", "RGB skew max", "ns"))
VGA_CUSTOM_SPEC_OPERATORS = {"vhigh_min": ">=", "vhigh_max": "<=", "vlow_min": ">=", "vlow_max": "<=", "vmax": "<=", "vmin": ">=", "rise": "<=", "fall": "<=", "skew": "<="}

# M-PIC R1 v1.11 SGPIO electrical/timing limits, in the units presented by
# the SGPIO report.  Frequency is intentionally split into a lower and upper
# limit so a custom table can represent the required 5--25 MHz window.
SGPIO_CUSTOM_SPEC_FIELDS = (
    ("vmax", "Vmax", "V"), ("vmin", "Vmin", "V"),
    ("vih_min", "VIH min", "V"), ("vil_max", "VIL max", "V"),
    ("rise", "tR", "ns"), ("fall", "tF", "ns"),
    ("frequency_min", "Clock frequency min", "MHz"),
    ("frequency_max", "Clock frequency max", "MHz"),
    ("setup", "Tsetup", "ns"), ("hold", "Thold", "ns"),
)
SGPIO_CUSTOM_SPEC_OPERATORS = {
    "vmax": "<=", "vmin": ">=", "vih_min": ">=", "vil_max": "<=",
    "rise": "<=", "fall": "<=", "frequency_min": ">=",
    "frequency_max": "<=", "setup": ">=", "hold": ">=",
}

# M-PESTI R1 v1.2 RC2 electrical and AC timing limits.  The custom dialog
# stores values in the display units used by PESTI_measurement.xlsx.
PESTI_CUSTOM_SPEC_FIELDS = (
    ("vmax", "Vmax", "V"), ("vmin", "Vmin", "V"),
    ("vih_min", "VIH min", "V"), ("vil_max", "VIL max", "V"),
    ("rise", "tR", "ns"), ("fall", "tF", "ns"),
    ("iidle", "tIIDLE", "ns"), ("tidle", "tTIDLE", "ns"),
    ("dptar", "tDPTAR", "ns"), ("aptar_min", "tAPTAR min", "us"),
    ("aptar_max", "tAPTAR max", "us"), ("apbi", "tAPBI", "us"),
    ("abreak_min", "tABREAK min", "us"), ("abreak_max", "tABREAK max", "us"),
    ("dbreak", "tDBREAK", "us"),
)
PESTI_CUSTOM_SPEC_OPERATORS = {
    "vmax": "<=", "vmin": ">=", "vih_min": ">=", "vil_max": "<=",
    "rise": "<=", "fall": "<=", "iidle": ">=", "tidle": "<=",
    "dptar": ">=", "aptar_min": ">=", "aptar_max": "<=", "apbi": ">=",
    "abreak_min": ">=", "abreak_max": "<=", "dbreak": ">=",
}


@dataclass
class ChannelConfig:
    enabled: bool
    label: str
    source: str
    line: str                 # SCL or SDA
    driver: str               # Master, Slave, or Bus
    location: str


@dataclass
class Waveform:
    time: np.ndarray
    volts: np.ndarray
    source: str
    raw: np.ndarray | None = None
    preamble: str | None = None
    clipping: bool | None = None

    @cached_property
    def dt(self) -> float:
        return float(np.median(np.diff(self.time)))


@dataclass
class Edge:
    index: int
    time: float
    direction: str            # rise or fall


@dataclass
class Metric:
    name: str
    value: float | None
    unit: str
    cursor_start: float | None = None
    cursor_end: float | None = None
    horizontal_level: float | None = None
    reference_level: float | None = None
    reason: str | None = None
    candidates: tuple["Metric", ...] = ()
    roundoff: float = 0.0
    bound: str | None = None


@dataclass(frozen=True)
class I3CSpec:
    """Electrical limits used by the I3C report (I3C v1.2 Tables 49/50)."""

    name: str
    clock_max_hz: float
    low_min: float
    high_min: float
    rise_fall_max: float
    data_setup_min: float


# The I3C frame begins in Open-Drain mode (Table 49) and its SDR data phase
# uses Push-Pull timing (Table 50).  The report deliberately exposes both
# sections, matching the supplied I3C_measurement.xlsx worksheet.
I3C_OPEN_DRAIN = I3CSpec("Open Drain", 5e6, 200e-9, 200e-9, 300e-9, 3e-9)
I3C_PUSH_PULL = I3CSpec("Push Pull SDR", 12.5e6, 32e-9, 32e-9, 60e-9, 0.0)


@dataclass
class I3CChannelConfig:
    enabled: bool
    label: str
    source: str
    line: str
    driver: str
    location: str


@dataclass
class SPIChannelConfig:
    enabled: bool
    label: str
    source: str
    signal: str               # CLK, CS, MOSI, MISO
    location: str


@dataclass
class QSPIChannelConfig:
    enabled: bool
    label: str
    source: str
    signal: str               # CLK, CS, IO0 ... IO3
    location: str
    direction: str            # Write or Read


@dataclass
class JTAGChannelConfig:
    enabled: bool
    label: str
    source: str
    signal: str               # TCK, TMS, TDI, TDO, TRST, SRST
    location: str
    direction: str            # Write or Read


@dataclass
class UARTChannelConfig:
    enabled: bool
    label: str
    source: str
    direction: str            # TX or RX
    location: str
    voltage_level: str = "1.8V"


@dataclass
class VGAChannelConfig:
    enabled: bool
    label: str
    source: str
    signal: str               # R, G, B, HSYNC, VSYNC
    location: str


@dataclass
class SGPIOChannelConfig:
    enabled: bool
    label: str
    source: str
    signal: str               # SCLK, SLOAD, SDI, SDO (unique within each side)
    driver: str               # Master / Slave
    location: str


@dataclass
class PESTIChannelConfig:
    enabled: bool
    label: str
    source: str
    endpoint: str             # Initiator or Target
    location: str
