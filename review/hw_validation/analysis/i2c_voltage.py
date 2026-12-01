"""I2C electrical measurements over a window selected by the profile."""

import numpy as np

from .i2c_timing import interval_metric, SignalCleaner
from ..core.models import Metric, Waveform


LEVELS = {"high_voltage", "low_voltage"}
PEAKS = {"overshoot", "undershoot"}
EXCURSIONS = {"high_excursion_depth", "high_excursion_duration"}
STATISTICS = {"min": np.min, "max": np.max, "median": np.median, "mean": np.mean}


def measure_voltage(waveform: Waveform, method: str, window: tuple[float, float], *,
                    statistic: str, threshold: float | None, amplitude_mode: str,
                    reference: float | None, cleaner: SignalCleaner | None) -> Metric:
    time, volts = waveform.time, waveform.volts
    start, stop = window
    unit = "s" if method == "high_excursion_duration" else "V"
    if start < time[0] or stop > time[-1]:
        return Metric(method, None, unit, reason="Measurement window is outside the available waveform.")
    begin = np.searchsorted(time, start, side="left")
    end = np.searchsorted(time, stop, side="right")
    if end - begin < 2:
        return Metric(method, None, unit, reason="Measurement window contains fewer than two samples.")
    x, y = time[begin:end], volts[begin:end]
    if method in LEVELS:
        value = float(STATISTICS[statistic](y))
        return Metric(method, value, "V", start, stop, value)
    if method in PEAKS:
        high_peak = method == "overshoot"
        index = int(np.argmax(y) if high_peak else np.argmin(y))
        peak = float(y[index])
        value = peak
        if amplitude_mode == "relative":
            if reference is None and cleaner is not None:
                reference = cleaner.v_high if high_peak else cleaner.v_low
            if reference is None:
                return Metric(method, None, "V", reason="Relative peak requires a reference voltage.")
            value = max(0., peak - reference if high_peak else reference - peak)
        timestamp = float(x[index])
        return Metric(method, value, "V", timestamp, timestamp, peak, reference)

    # Include interpolated values at both gate boundaries. Only excursions with
    # both crossings inside the gate can produce an exact duration.
    interior = (x > start) & (x < stop)
    gate_start, gate_stop = np.interp((start, stop), time, volts)
    x = np.r_[start, x[interior], stop]
    y = np.r_[gate_start, y[interior], gate_stop]
    below = y < threshold
    runs = np.flatnonzero(np.diff(np.r_[False, below, False]))
    candidates = []
    incomplete = False
    for left, right in zip(runs[::2], runs[1::2]):
        if left == 0 or right == x.size:
            incomplete = True
            continue

        def cross(index: int) -> float:
            return float(x[index - 1] + (threshold - y[index - 1]) *
                         (x[index] - x[index - 1]) / (y[index] - y[index - 1]))

        first, second = cross(left), cross(right)
        if unit == "s":
            candidates.append(interval_metric(method, first, second, threshold, threshold))
        else:
            minimum = float(np.min(y[left:right]))
            candidates.append(Metric(method, threshold - minimum, unit, first, second, minimum, threshold))
    reason = "A HIGH excursion is cut by the measurement window." if incomplete else None
    if not candidates:
        return Metric(method, None if incomplete else 0., unit, start, stop, threshold, reason=reason)
    result = max(candidates, key=lambda item: item.value)
    return Metric(method, result.value, unit, result.cursor_start, result.cursor_end,
                  result.horizontal_level, result.reference_level, reason, tuple(candidates), result.roundoff)
