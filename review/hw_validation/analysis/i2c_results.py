"""Shared I2C profile, measurement and verdict logic for replay, GUI and Excel."""

import math
import operator
from dataclasses import dataclass, replace
from typing import Iterable

import numpy as np

from .i2c_timing import I2CDecoder, I2CEvent, SignalCleaner, TimingAnalyzer
from .i2c_uncertainty import TimingUncertainty
from .i2c_voltage import EXCURSIONS, LEVELS, PEAKS, STATISTICS, measure_voltage
from ..core.models import ChannelConfig, Metric, Waveform


OPERATORS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
UNIT_SCALE = {"s": 1., "ns": 1e9, "us": 1e6, "µs": 1e6, "Hz": 1., "kHz": 1e-3, "V": 1.}
METRICS = {
    "data_setup": ("su_dat", "ns", "SDA"), "data_hold": ("hd_dat", "ns", "SDA"),
    "start_setup": ("su_sta", "ns", "SDA"), "start_hold": ("hd_sta", "ns", "SDA"),
    "stop_setup": ("su_sto", "ns", "SDA"), "high": ("high", "us", "SCL"),
    "low": ("low", "us", "SCL"), "frequency": ("frequency", "kHz", "SCL"),
    "rise": ("rise", "ns", ""), "fall": ("fall", "ns", ""),
    "overshoot": ("overshoot", "V", ""), "undershoot": ("undershoot", "V", ""),
    "rise_ringback": ("rise_ringback", "V", ""), "fall_ringback": ("fall_ringback", "V", ""),
    "high_voltage": ("high_voltage", "V", ""), "low_voltage": ("low_voltage", "V", ""),
    "high_excursion_depth": ("high_excursion_depth", "V", ""),
    "high_excursion_duration": ("high_excursion_duration", "ns", ""),
}
PAIRED = {"su_dat", "hd_dat", "su_sta", "hd_sta", "su_sto"}
DTA_METRICS = PAIRED | {"high", "low", "rise", "fall"}


@dataclass(frozen=True)
class I2CTest:
    test_id: str
    method: str
    unit: str
    limits: tuple[tuple[str, float], ...]
    source: str = ""
    signals: tuple[str, ...] = ()
    timing_crossing_v: tuple[tuple[str, float], ...] = ()
    timing_low_v: float | None = None
    timing_high_v: float | None = None
    logic_low_v: float | None = None
    logic_high_v: float | None = None
    driver: str = ""
    histogram: tuple[tuple[str, float], ...] = ()
    ack_required: bool = False
    stimulus_bits: tuple[tuple[int, int], ...] = ()
    window_s: tuple[float, float] | None = None
    statistic: str = "median"
    threshold_v: float | None = None
    amplitude_mode: str = "absolute"
    reference_v: float | None = None
    clip_low_v: float | None = None
    clip_high_v: float | None = None


@dataclass(frozen=True)
class I2CProfile:
    profile_id: str
    revision: str
    device: str
    frequency_hz: float
    tests: tuple[I2CTest, ...]
    board: str = ""
    scope_settings: tuple[tuple[str, float], ...] = ()
    timing_uncertainty: TimingUncertainty | None = None

    @classmethod
    def from_dict(cls, data: dict) -> "I2CProfile":
        if data.get("schema_version") != 1 or data.get("interface") != "I2C":
            raise ValueError("Expected a version 1 I2C profile.")
        tests = []
        ids = set()
        for item in data["tests"]:
            test_id = item["test_id"]
            if not isinstance(test_id, str) or not test_id.strip() or test_id in ids:
                raise ValueError("Each I2C test must have a unique ID.")
            ids.add(test_id)
            method = item["method"].removeprefix("i2c.")
            if method not in METRICS:
                raise ValueError(f"Unsupported I2C test method {method}.")
            _, default_unit, _ = METRICS[method]
            unit = item.get("unit", default_unit)
            compatible = ({"s", "ns", "us", "µs"} if default_unit in {"ns", "us"}
                          else {"Hz", "kHz"} if default_unit == "kHz" else {"V"})
            if unit not in compatible:
                raise ValueError(f"{test_id}: unit {unit} is not compatible with {method}.")
            limits = tuple((limit["op"], float(limit["value"])) for limit in item.get("limits", []))
            for comparison, value in limits:
                if comparison not in OPERATORS or not math.isfinite(value):
                    raise ValueError(f"{test_id}: invalid limit.")
            if len(limits) > 2 or (len(limits) == 2 and
                                   {comparison[0] for comparison, _ in limits} != {"<", ">"}):
                raise ValueError(f"{test_id}: use at most one lower and one upper limit.")
            if len(limits) == 2:
                lower, upper = sorted(limits, key=lambda limit: limit[0][0] != ">")
                if lower[1] > upper[1] or (lower[1] == upper[1] and (lower[0], upper[0]) != (">=", "<=")):
                    raise ValueError(f"{test_id}: lower and upper limits conflict.")
            source = item.get("source", "")
            if limits and not source:
                raise ValueError(f"{test_id}: limits require a source.")
            crossings = tuple((signal.upper(), float(value))
                              for signal, value in item.get("timing_crossing_v", {}).items())
            if any(signal not in {"SCL", "SDA"} or not math.isfinite(value) for signal, value in crossings):
                raise ValueError(f"{test_id}: invalid per-signal timing crossings.")
            signals = tuple(signal.upper() for signal in item.get("signals", []))
            if any(signal not in {"SCL", "SDA"} for signal in signals):
                raise ValueError(f"{test_id}: expected SCL or SDA.")
            def pair(low_key: str, high_key: str) -> tuple[float | None, float | None]:
                low, high = item.get(low_key), item.get(high_key)
                if low is None and high is None:
                    return None, None
                if low is None or high is None or not math.isfinite(float(low)) or not math.isfinite(float(high)) or float(low) >= float(high):
                    raise ValueError(f"{test_id}: {low_key} and {high_key} must be finite and ordered.")
                return float(low), float(high)
            timing = pair("timing_low_v", "timing_high_v")
            logic = pair("logic_low_v", "logic_high_v")
            histogram = tuple((name, float(value)) for name, value in item.get("histogram", {}).items())
            options = {"bin_width_v", "plateau_half_width_v", "minimum_hold_s", "minimum_separation_v"}
            if any(name not in options or not math.isfinite(value) or value <= 0 for name, value in histogram):
                raise ValueError(f"{test_id}: invalid histogram settings.")
            ack_required = item.get("ack_required", False)
            if not isinstance(ack_required, bool) or (ack_required and method not in {"data_setup", "data_hold"}):
                raise ValueError(f"{test_id}: ACK qualification requires a data setup or hold test.")
            if ack_required and not crossings and timing[0] is None:
                raise ValueError(f"{test_id}: ACK timing requires confirmed timing crossings.")
            stimulus_bits = tuple((bit["clock"], bit["value"]) for bit in item.get("stimulus_bits", []))
            if stimulus_bits and (ack_required or method not in {"data_setup", "data_hold"}):
                raise ValueError(f"{test_id}: stimulus bits apply to data setup/hold without ACK qualification.")
            if (any(type(clock) is not int or clock < 1 or type(value) is not int or value not in {0, 1}
                    for clock, value in stimulus_bits)
                    or len({clock for clock, _ in stimulus_bits}) != len(stimulus_bits)):
                raise ValueError(f"{test_id}: stimulus clock numbers must be unique positive integers and bit values 0 or 1.")
            window = tuple(float(value) for value in item["window_s"]) if "window_s" in item else None
            if window is not None and (len(window) != 2 or not all(map(math.isfinite, window)) or window[0] >= window[1]):
                raise ValueError(f"{test_id}: provide two ordered times in window_s.")
            if window is not None and method not in LEVELS | PEAKS | EXCURSIONS:
                raise ValueError(f"{test_id}: window_s applies to electrical measurements.")
            statistic, amplitude_mode = item.get("statistic", "median"), item.get("amplitude_mode", "absolute")
            if statistic not in STATISTICS or amplitude_mode not in {"absolute", "relative"}:
                raise ValueError(f"{test_id}: unsupported statistic or amplitude mode.")
            if amplitude_mode == "relative" and (method not in PEAKS or window is None):
                raise ValueError(f"{test_id}: relative amplitude requires an overshoot/undershoot window.")
            voltages = {}
            for key in ("threshold_v", "reference_v", "clip_low_v", "clip_high_v"):
                if item.get(key) is not None:
                    voltages[key] = float(item[key])
                    if not math.isfinite(voltages[key]):
                        raise ValueError(f"{test_id}: {key} must be finite.")
            if voltages.get("clip_low_v", -math.inf) >= voltages.get("clip_high_v", math.inf):
                raise ValueError(f"{test_id}: clipping levels must be ordered.")
            if method in EXCURSIONS and (window is None or "threshold_v" not in voltages):
                raise ValueError(f"{test_id}: HIGH excursion requires window_s and threshold_v.")
            tests.append(I2CTest(test_id, method, unit, limits, source, signals, crossings,
                                 *timing, *logic, item.get("driver", "").upper(), histogram, ack_required,
                                 stimulus_bits=stimulus_bits, window_s=window, statistic=statistic,
                                 amplitude_mode=amplitude_mode, **voltages))
        frequency = float(data["frequency_hz"])
        if not math.isfinite(frequency) or frequency <= 0 or not tests or not data["device"]:
            raise ValueError("An I2C profile requires a device, a positive frequency and at least one test.")
        settings = tuple((key, float(value)) for key, value in data.get("scope_settings", {}).items())
        positive = {"time_per_div_s", "record_length", "sample_rate_hz", "volts_per_div", "probe_attenuation"}
        for key, value in settings:
            if (key not in positive | {"trigger_level_v"} or not math.isfinite(value)
                    or (key in positive and value <= 0)
                    or (key == "record_length" and (value < 3 or value != int(value)))):
                raise ValueError(f"Invalid scope setting {key}.")
        uncertainty = TimingUncertainty.from_dict(data["timing_uncertainty"]) if "timing_uncertainty" in data else None
        return cls(data["profile_id"], str(data["revision"]), data["device"], frequency, tuple(tests),
                   data.get("board", ""), settings, uncertainty)


@dataclass(frozen=True)
class I2CTimingMargin:
    """Margins in the test's reporting unit for the least adjusted margin event."""

    measured: float
    nominal: float
    dta_rms: float
    allowance: float
    adjusted: float
    cursor_start_s: float
    cursor_end_s: float


@dataclass(frozen=True)
class I2CResult:
    test: I2CTest
    channel: str | None
    metric: Metric
    verdict: str
    reason: str
    timing_thresholds: dict[str, tuple[float, float]]
    clock_channel: str | None = None
    timing_margin: I2CTimingMargin | None = None
    timing_margin_note: str = ""

    @property
    def near_limit(self) -> bool:
        return self.verdict == "PASS" and self.timing_margin is not None and self.timing_margin.adjusted <= 0

    @property
    def warning(self) -> str:
        return "Near limit" if self.near_limit else ""

    @property
    def marker_channels(self) -> tuple[str | None, str | None]:
        if self.clock_channel is None:
            return self.channel, self.channel
        if self.test.method in {"data_hold", "start_setup", "stop_setup"}:
            return self.clock_channel, self.channel
        return self.channel, self.clock_channel


@dataclass
class I2CAnalysis:
    results: list[I2CResult]
    events: list[I2CEvent]
    decode_reason: str
    cleaners: dict[str, SignalCleaner]

    @property
    def verdict(self) -> str:
        if any(result.verdict == "FAIL" for result in self.results):
            return "FAIL"
        if self.results and all(result.verdict == "PASS" for result in self.results):
            return "PASS"
        return "INCONCLUSIVE"


def _valid_candidates(metric: Metric) -> tuple[Metric, ...]:
    return tuple(item for item in (metric.candidates or (metric,))
                 if item.value is not None and math.isfinite(item.value))


def _limit_distances(test: I2CTest, item: Metric) -> Iterable[tuple[str, float]]:
    for comparison, target in test.limits:
        limit = target / UNIT_SCALE[test.unit]
        difference = item.value - limit
        roundoff = item.roundoff + math.ulp(item.value) + math.ulp(limit)
        yield comparison, 0. if abs(difference) <= roundoff else difference


def _signed_margin(comparison: str, difference: float) -> float:
    return difference if comparison.startswith(">") else -difference


def evaluate(test: I2CTest, metric: Metric) -> tuple[Metric, str, str]:
    candidates = _valid_candidates(metric)
    if not candidates:
        return metric, "INCONCLUSIVE", metric.reason or "No valid measurement event."
    if not test.limits:
        return metric, "INCONCLUSIVE", "No confirmed limit for this test."

    if metric.bound:
        opposing = "<" if metric.bound == "lower" else ">"
        for comparison, difference in _limit_distances(test, metric):
            if comparison.startswith(opposing) and not OPERATORS[comparison](difference, 0.):
                return metric, "FAIL", f"The measured {metric.bound} bound violates the applied limit."
        return metric, "INCONCLUSIVE", metric.reason or f"Only a {metric.bound} bound could be established."

    def score(item: Metric) -> tuple[bool, float, float]:
        # Compare in the metric's native unit to avoid a round trip at exact boundaries.
        margins = []
        failed = False
        for comparison, difference in _limit_distances(test, item):
            margins.append(_signed_margin(comparison, difference))
            failed |= not OPERATORS[comparison](difference, 0.)
        return (not failed, min(margins), item.cursor_start if item.cursor_start is not None else math.inf)
    representative = min(candidates, key=score)
    passed, _, _ = score(representative)
    if passed and metric.reason:
        return representative, "INCONCLUSIVE", metric.reason
    return representative, "PASS" if passed else "FAIL", "" if passed else "Measured value violates an applied limit."


def _assess_timing_margin(result: I2CResult, metric: Metric, waveforms: dict[str, Waveform],
                          uncertainty: TimingUncertainty) -> I2CResult:
    if uncertainty.note:
        return replace(result, timing_margin_note=f"DTA unavailable. {uncertainty.note}")
    first, second = result.marker_channels
    missing = {first, second} - uncertainty.channels.keys()
    if missing:
        reasons = [uncertainty.channel_notes.get(source, f"Missing settings for {source}.")
                   for source in sorted(missing)]
        detail = "DTA unavailable. " + " ".join(reasons)
        return replace(result, timing_margin_note=detail)
    channels = waveforms[first], waveforms[second]
    scale = UNIT_SCALE[result.test.unit]
    skew = uncertainty.residual_skew_s if first != second else 0.
    closest = None
    unavailable = 0
    for item in _valid_candidates(metric):
        dta = uncertainty.estimate(item, *channels)
        if dta is None:
            unavailable += 1
            continue
        nominal = min(_signed_margin(comparison, difference)
                      for comparison, difference in _limit_distances(result.test, item)) * scale
        allowance = (uncertainty.warning_factor * dta + skew) * scale
        if not math.isfinite(nominal) or not math.isfinite(allowance):
            unavailable += 1
            continue
        assessment = I2CTimingMargin(item.value * scale, nominal, dta * scale, allowance,
                                     nominal - allowance, item.cursor_start, item.cursor_end)
        if closest is None or assessment.adjusted < closest.adjusted:
            closest = assessment
    note = (f"DTA unavailable for {unavailable} event(s). It requires two valid crossings and a duration under 1 ms."
            if unavailable else "")
    return replace(result, timing_margin=closest, timing_margin_note=note)


def _reference_tests(channels: Iterable[ChannelConfig], custom_specs: dict) -> Iterable[tuple[I2CTest, ChannelConfig]]:
    for channel in channels:
        rules = next((rules for driver, rules in custom_specs.items()
                      if driver.casefold() == channel.driver.casefold()), {})
        for method, (key, unit, line) in METRICS.items():
            if line and channel.line.upper() != line:
                continue
            rule = rules.get(key)
            yield I2CTest(f"{channel.source}:{key}", method, unit, (rule,) if rule else (),
                          "User-defined criteria" if rule else ""), channel


def _clipping_reason(waveform: Waveform, test: I2CTest) -> str | None:
    if waveform.clipping is True:
        return "Scope reports clipping for this waveform."
    selection = slice(None)
    if test.window_s:
        start, stop = test.window_s
        selection = (waveform.time >= start) & (waveform.time <= stop)
    if test.clip_high_v is not None and np.any(waveform.volts[selection] >= test.clip_high_v):
        return "Samples reached the confirmed upper clipping level."
    if test.clip_low_v is not None and np.any(waveform.volts[selection] <= test.clip_low_v):
        return "Samples reached the confirmed lower clipping level."
    raw = waveform.raw
    if waveform.clipping is None and raw is not None and raw.dtype.kind == "i":
        limits = np.iinfo(raw.dtype)
        values = raw[selection]
        if np.any((values == limits.min) | (values == limits.max)):
            return "Samples reached the integer transfer range and clipping could not be ruled out."
    return None


def analyze(channels: list[ChannelConfig], waveforms: dict[str, Waveform], *,
            profile: I2CProfile | None = None, custom_specs: dict | None = None,
            errors: dict[str, str] | None = None, timing_uncertainty: TimingUncertainty | None = None) -> I2CAnalysis:
    uncertainty = timing_uncertainty if timing_uncertainty is not None else (profile.timing_uncertainty if profile else None)
    capture_errors = errors or {}
    errors = dict(capture_errors)
    cleaners = {}
    decode_reason = ""
    tests = list(_reference_tests(channels, custom_specs or {})) if profile is None else []
    if profile:
        for test in profile.tests:
            _, _, line = METRICS[test.method]
            applicable = [channel for channel in channels if
                          (not line or channel.line.upper() == line)
                          and (not test.signals or channel.line.upper() in test.signals)
                          and (not test.driver or channel.driver.upper() == test.driver)]
            tests.extend((test, channel) for channel in applicable or [None])
    clock, data = (next((channel for channel in channels if channel.line.upper() == line and
                         channel.driver.upper() in {"MASTER", "BUS"}), None) for line in ("SCL", "SDA"))
    logic_options = {(test.logic_low_v, test.logic_high_v, test.histogram)
                     for test, _ in tests if test.logic_low_v is not None or test.histogram}
    if len(logic_options) > 1:
        raise ValueError("I2C tests sharing a capture must use one set of logic and histogram settings.")
    low, high, histogram = next(iter(logic_options), (None, None, ()))
    for source, waveform in waveforms.items():
        try:
            cleaners[source] = SignalCleaner(waveform, logic_thresholds=(low, high) if low is not None else None,
                                             histogram_settings=dict(histogram))
        except ValueError as error:
            errors[source] = f"{source}: {error}"
    pair = [channel.source for channel in (clock, data) if channel is not None]
    events = []
    if len(pair) == 2 and all(source in cleaners for source in pair):
        events = I2CDecoder(cleaners[pair[0]], cleaners[pair[1]]).decode_events()
        if not events:
            decode_reason = "No I2C START found on the mapped channels."
    else:
        decode_reason = "I2C Decode requires valid waveforms for mapped SCL and SDA. " + " ".join(
            errors.get(source, f"{source}: no waveform.") for source in pair if source not in cleaners)

    results = []
    metrics_cache = {}
    active_windows = []
    start = None
    for event in events:
        if (event.kind in {"START", "R.START", "STOP"}) and start is not None:
            active_windows.append((start, event.start))
            start = None
        if event.kind in {"START", "R.START"}:
            start = event.start
    if start is not None and len(pair) == 2:
        active_windows.append((start, min(float(waveforms[source].time[-1]) for source in pair)))
    # A repeated START interrupting an incomplete byte or ACK may be a
    # timing violation. Decode alone cannot identify the intended next bit.
    local_events = {tuple(pair): events}
    for test, channel in tests:
        key, _, _ = METRICS[test.method]
        threshold_map = dict(test.timing_crossing_v)
        timing = {}
        local_clock = None
        metric = Metric(key, None, "V" if test.unit == "V" else "Hz" if test.unit in {"Hz", "kHz"} else "s")
        if channel is not None and channel.source in waveforms and channel.source not in capture_errors:
            raw = waveforms[channel.source]
        else:
            raw = None
        clip_reason = _clipping_reason(raw, test) if raw is not None else None
        if clip_reason and key in PEAKS and test.window_s and test.amplitude_mode == "absolute":
            metric = measure_voltage(raw, key, test.window_s, statistic=test.statistic,
                                     threshold=test.threshold_v, amplitude_mode="absolute",
                                     reference=None, cleaner=None)
            if metric.value is not None:
                metric.bound = "lower" if key == "overshoot" else "upper"
            metric.reason = clip_reason
        elif clip_reason:
            metric.reason = clip_reason
        elif raw is not None and test.window_s is not None and key in LEVELS | PEAKS | EXCURSIONS:
            metric = measure_voltage(raw, key, test.window_s, statistic=test.statistic,
                                     threshold=test.threshold_v, amplitude_mode=test.amplitude_mode,
                                     reference=test.reference_v, cleaner=cleaners.get(channel.source))
        elif raw is not None and key in LEVELS | EXCURSIONS and (test.limits or key in EXCURSIONS):
            metric.reason = "Confirm the waveform window for this voltage measurement."
        elif channel is None or channel.source not in cleaners:
            metric.reason = errors.get(channel.source, f"{channel.source}: no valid waveform.") if channel else "No enabled channel for this test."
        else:
            primary = cleaners[channel.source]
            local_clock = next((probe for probe in channels if probe.line.upper() == "SCL"
                                and probe.driver.casefold() == channel.driver.casefold()), None)
            if key in PAIRED and (local_clock is None or local_clock.source not in cleaners):
                metric.reason = errors.get(local_clock.source, f"{local_clock.source}: no valid SCL waveform.") if local_clock else "Missing SCL mapping for this probe."
            elif key in PAIRED and (clock_reason := _clipping_reason(waveforms[local_clock.source], test)):
                metric.reason = f"SCL: {clock_reason}"
            else:
                observed = (channel, local_clock) if key in PAIRED else (channel,)
                for probe in observed:
                    cleaner = cleaners[probe.source]
                    swing = cleaner.v_high - cleaner.v_low
                    if probe.line.upper() in threshold_map:
                        level = threshold_map[probe.line.upper()]
                        timing[probe.source] = (level, level)
                    elif test.timing_low_v is not None:
                        timing[probe.source] = (test.timing_low_v, test.timing_high_v)
                    else:
                        timing[probe.source] = (cleaner.v_low + .3 * swing, cleaner.v_low + .7 * swing)
                try:
                    if key in PAIRED:
                        clock_cleaner = cleaners[local_clock.source]
                        local_pair = (local_clock.source, channel.source)
                        if local_pair not in local_events:
                            local_events[local_pair] = I2CDecoder(clock_cleaner, primary).decode_events()
                        pair_events = local_events[local_pair]
                        first_start = next((event.start for event in pair_events if event.kind == "START"), None)
                        interrupted = {event.segment for event in pair_events if event.kind == "R.START"}
                        ambiguous_data = any(not event.complete and event.segment + 1 in interrupted for event in pair_events)
                        ack_times = tuple(event.start for event in pair_events if event.kind == "ACK") if test.ack_required else None
                        cache_key = (channel.source, local_clock.source, tuple(timing.items()), ack_times)
                        if test.limits and test.timing_low_v is None and not {"SCL", "SDA"} <= threshold_map.keys():
                            metric.reason = "Confirm the timing crossings for both SCL and SDA in the I2C profile."
                        elif test.ack_required and not ack_times:
                            metric.reason = "No qualified ACK event."
                        elif test.stimulus_bits and first_start is None:
                            metric.reason = "Stimulus bit numbering requires an observed START."
                        elif test.stimulus_bits:
                            metric = TimingAnalyzer.stimulus_data_timing(
                                clock_cleaner, primary, test.method, test.stimulus_bits, first_start, timing)
                        else:
                            if cache_key not in metrics_cache:
                                metrics_cache[cache_key] = TimingAnalyzer(primary).i2c_metrics(
                                    clock_cleaner, primary, data_windows=active_windows,
                                    timing_thresholds=timing, ack_times=ack_times,
                                    protocol_events=local_events[local_pair])
                            metric = metrics_cache[cache_key][key]
                            if ambiguous_data and key in {"su_dat", "hd_dat"}:
                                metric = replace(metric, reason="An interrupted byte may contain a timing violation. Confirm the stimulus bits.")
                    elif key in {"high_voltage", "low_voltage"}:
                        volts = primary.v_high if key == "high_voltage" else primary.v_low
                        metric = Metric("HIGH voltage" if key == "high_voltage" else "LOW voltage", volts, "V")
                    else:
                        bounds = timing[channel.source]
                        cache_key = (channel.source, bounds)
                        if cache_key not in metrics_cache:
                            metrics_cache[cache_key] = TimingAnalyzer(primary).signal_metrics(voltage_thresholds=bounds)
                        metric = metrics_cache[cache_key][key]
                except ValueError as error:
                    metric.reason = str(error)
        representative, verdict, reason = evaluate(test, metric)
        result = I2CResult(test, channel.source if channel else None, representative,
                           verdict, reason, timing, local_clock.source if local_clock and key in PAIRED else None)
        if uncertainty and key in DTA_METRICS and verdict == "PASS":
            result = _assess_timing_margin(result, metric, waveforms, uncertainty)
        results.append(result)
    return I2CAnalysis(results, events, decode_reason.strip(), cleaners)
