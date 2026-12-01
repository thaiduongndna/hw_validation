"""Tektronix 6 Series B delta-time estimates for I2C threshold crossings."""

import math
from dataclasses import dataclass, field, replace

from ..core.models import Metric, Waveform


TEK_DTA_MODELS = {"MSO64B": 4, "MSO66B": 6}

# Tektronix 077169505, Random Noise, Sample mode, 1 MΩ at 12.5/25 GS/s.
# Keys are input mV/div. Values are mV RMS in bandwidth order below.
_BANDWIDTHS_MHZ = (20, 200, 250, 350, 500)
_SAMPLE_NOISE_MV = {
    1: (.102, .153, .153, .190, .262),
    2: (.111, .153, .156, .195, .285),
    5: (.140, .175, .183, .223, .311),
    10: (.226, .242, .259, .281, .370),
    20: (.398, .398, .398, .473, .536),
    50: (.994, .994, .994, .896, 1.1),
    100: (1.99, 1.99, 1.99, 2.08, 2.39),
    1000: (19.9, 21.8, 22.1, 22.3, 25.9),
}


@dataclass(frozen=True)
class ScopeTimingChannel:
    input_noise_rms_v: float
    bandwidth_hz: float
    volts_per_div: float
    probe_attenuation: float = 1.0
    noise_source: str = "Manual"

    @property
    def waveform_noise_rms_v(self) -> float:
        dynamic_noise = math.sqrt(self.bandwidth_hz / 8e9) * 19.9e-3 * self.volts_per_div
        return math.hypot(self.input_noise_rms_v, dynamic_noise) * self.probe_attenuation


@dataclass(frozen=True)
class TimingUncertainty:
    model: str = ""
    channels: dict[str, ScopeTimingChannel] = field(default_factory=dict)
    warning_factor: float = 1.0
    residual_skew_s: float = 0.0
    mode: str = "manual"
    channel_notes: dict[str, str] = field(default_factory=dict)
    note: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "TimingUncertainty":
        if not isinstance(data, dict):
            raise ValueError("timing_uncertainty requires an object.")
        mode = str(data.get("mode", "manual")).lower()
        factor = float(data.get("warning_factor", 1.0))
        skew = float(data.get("residual_skew_s", 0.0))
        if mode not in {"auto", "manual"} or not math.isfinite(factor) or factor <= 0 or not math.isfinite(skew) or skew < 0:
            raise ValueError("timing_uncertainty requires Auto or Manual, a positive factor and nonnegative skew.")
        if mode == "auto":
            return cls(mode=mode, warning_factor=factor, residual_skew_s=skew)
        model = str(data.get("model", "")).upper()
        if model not in TEK_DTA_MODELS:
            raise ValueError("timing_uncertainty requires a Tektronix MSO64B or MSO66B model.")
        if not isinstance(data.get("channels"), dict) or not data["channels"]:
            raise ValueError("Manual timing uncertainty requires channel settings.")
        channels = {}
        valid_channels = {f"CH{number}" for number in range(1, TEK_DTA_MODELS[model] + 1)}
        for name, values in data["channels"].items():
            source = name.upper()
            if source not in valid_channels or source in channels:
                raise ValueError(f"timing_uncertainty: invalid or duplicate channel {name}.")
            if not isinstance(values, dict):
                raise ValueError(f"timing_uncertainty: {source} requires an object with channel settings.")
            channel = ScopeTimingChannel(**{key: float(value) for key, value in values.items()})
            if not all(math.isfinite(value) and value > 0 for value in (
                channel.input_noise_rms_v, channel.bandwidth_hz, channel.volts_per_div, channel.probe_attenuation,
            )):
                raise ValueError(f"timing_uncertainty: {source} settings must be finite and positive.")
            channels[source] = channel
        return cls(model, channels, factor, skew)

    def resolve_auto(self, capture: dict, sources: list[str]) -> "TimingUncertainty":
        if not isinstance(capture, dict) or not capture:
            return replace(self, note="No scope settings were saved for this capture.")
        model = str(capture.get("model", "")).strip().upper()
        if model not in TEK_DTA_MODELS:
            return replace(self, model=model, note=f"No automatic DTA data for scope model {model or 'unknown'}.")
        if capture.get("error"):
            return replace(self, model=model, note=str(capture["error"]))
        try:
            sample_rate = float(capture["sample_rate_hz"])
        except (KeyError, TypeError, ValueError):
            return replace(self, model=model, note="Capture sample rate is unavailable.")
        if str(capture.get("acquisition_mode", "")).upper() not in {"SAMPLE", "SAM"} or not any(
            math.isclose(sample_rate, rate, rel_tol=1e-6) for rate in (12.5e9, 25e9)
        ):
            return replace(self, model=model, note="Automatic DTA requires Sample mode at 12.5 or 25 GS/s.")
        channels, notes = {}, {}
        for source in sources:
            try:
                channels[source] = _lookup_channel(capture, source)
            except ValueError as error:
                notes[source] = f"{source}: {error}"
        return replace(self, model=model, channels=channels, channel_notes=notes)

    def estimate(self, metric: Metric, first: Waveform, second: Waveform) -> float | None:
        duration = abs(metric.value)
        if duration >= 1e-3:
            return None
        terms = []
        for waveform, timestamp, level in (
            (first, metric.cursor_start, metric.horizontal_level),
            (second, metric.cursor_end, metric.reference_level),
        ):
            if timestamp is None or level is None:
                return None
            index = int(waveform.time.searchsorted(timestamp))
            if index == 0 or index == len(waveform.time):
                return None
            before, after = waveform.volts[index - 1:index + 1]
            if before == after or not min(before, after) <= level <= max(before, after):
                return None
            slope = abs(float(after - before)) / float(waveform.time[index] - waveform.time[index - 1])
            if not math.isfinite(slope) or slope <= 0:
                return None
            terms.append(self.channels[waveform.source].waveform_noise_rms_v / slope)
        aperture_jitter = 80e-15 if duration < 1e-6 else 130e-15
        return math.hypot(*terms, aperture_jitter) + 20e-9 * duration


def _lookup_channel(capture: dict, source: str) -> ScopeTimingChannel:
    def read(field: str) -> float:
        raw = capture.get(f"{source}_{field}")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{field} is unavailable.") from None
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"Invalid {field}.")
        return value

    if not math.isclose(read("termination_ohm"), 1e6, rel_tol=1e-6):
        raise ValueError("Automatic DTA requires 1 MΩ input termination.")
    if str(capture.get(f"{source}_probe_units", "")).strip('"').upper() != "V":
        raise ValueError("Automatic DTA requires a voltage probe.")
    if str(capture.get(f"{source}_external_units", "")).upper() not in {"0", "OFF"}:
        raise ValueError("Automatic DTA requires external units to be disabled.")
    bandwidth_hz = read("bandwidth_hz")
    index = next((i for i, bw in enumerate(_BANDWIDTHS_MHZ)
                  if math.isclose(bandwidth_hz, bw * 1e6, rel_tol=1e-6)), None)
    if index is None:
        raise ValueError(f"No automatic DTA entry for {bandwidth_hz / 1e6:g} MHz bandwidth.")
    gain = read("probe_gain") * read("external_gain")
    scale_mv = read("volts_per_div") * gain * 1000
    for scale, noises in _SAMPLE_NOISE_MV.items():
        if math.isclose(scale_mv, scale, rel_tol=1e-6):
            return ScopeTimingChannel(noises[index] / 1000, bandwidth_hz, scale_mv / 1000, 1 / gain,
                                      "Tektronix 077169505")
    if min(_SAMPLE_NOISE_MV) < scale_mv < max(_SAMPLE_NOISE_MV):
        # Use the larger adjacent value for in-between scales. The result is
        # an estimate because the manual specifies only discrete settings.
        lower = max(scale for scale in _SAMPLE_NOISE_MV if scale < scale_mv)
        upper = min(scale for scale in _SAMPLE_NOISE_MV if scale > scale_mv)
        noise = max(_SAMPLE_NOISE_MV[lower][index], _SAMPLE_NOISE_MV[upper][index])
        return ScopeTimingChannel(noise / 1000, bandwidth_hz, scale_mv / 1000, 1 / gain,
                                  f"Tektronix 077169505, adjacent {lower:g}–{upper:g} mV/div")
    raise ValueError(f"No automatic DTA entry for {scale_mv:g} mV/div at the scope input.")
