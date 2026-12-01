"""Shared protocol configurations, specifications, waveform and metric models."""

from ..core.models import (
    AUTO_I2C_SPECS, COMMON_VDD_VOLTS, I2C_SPECS, I2CSpec, I3C_OPEN_DRAIN,
    I3C_PUSH_PULL, I3CSpec, ChannelConfig, Edge, I3CChannelConfig,
    JTAGChannelConfig, Metric, PESTIChannelConfig, QSPIChannelConfig,
    SGPIOChannelConfig, SPIChannelConfig, UARTChannelConfig, VGAChannelConfig,
    Waveform,
)

__all__ = (
    "AUTO_I2C_SPECS", "COMMON_VDD_VOLTS", "I2C_SPECS", "I2CSpec",
    "I3C_OPEN_DRAIN", "I3C_PUSH_PULL", "I3CSpec", "ChannelConfig", "Edge",
    "I3CChannelConfig", "JTAGChannelConfig", "Metric", "PESTIChannelConfig",
    "QSPIChannelConfig", "SGPIOChannelConfig", "SPIChannelConfig",
    "UARTChannelConfig", "VGAChannelConfig", "Waveform",
)
