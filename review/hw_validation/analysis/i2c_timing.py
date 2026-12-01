from ..core.dependencies import *
from ..core.models import *
from bisect import bisect_left, bisect_right


def interval_metric(name: str, first: float, second: float,
                    first_level: float | None = None, second_level: float | None = None) -> Metric:
    duration = second - first
    # Interpolated timestamps each incur subtraction and rounding error.
    # Keep that bound separate from any engineering tolerance.
    roundoff = 2 * (math.ulp(first) + math.ulp(second) + math.ulp(duration))
    return Metric(name, duration, "s", first, second, first_level, second_level, roundoff=roundoff)

class SignalCleaner:
    """Digital hysteresis + run-length deglitching; raw amplitudes stay intact."""

    def __init__(self, waveform: Waveform, glitch_seconds: float = GLITCH_SECONDS, *,
                 logic_thresholds: tuple[float, float] | None = None,
                 histogram_settings: dict[str, float] | None = None) -> None:
        self.waveform = waveform
        self.glitch_seconds = glitch_seconds
        low, high = self._histogram_rail_levels(waveform.volts, waveform.time, **(histogram_settings or {}))
        if high - low < 0.02:
            raise ValueError(f"{waveform.source}: signal amplitude is too small to classify I2C logic.")
        self.v_low, self.v_high = float(low), float(high)
        self.v_mid = (self.v_low + self.v_high) / 2
        self.logic_thresholds = logic_thresholds
        self.state = self._deglitch(self._hysteresis_state())
        # State is immutable after construction.  Timing analysis, report
        # generation and decode repeatedly ask for the same edge list, so keep
        # one exact set of interpolated edges instead of rebuilding it.
        self._edges_cache: list[Edge] | None = None
        self._edge_indices: list[int] = []
        self._crossings: dict[tuple[int, str, float], float | None] = {}

    @staticmethod
    def _histogram_rail_levels(volts: np.ndarray, times: np.ndarray | None = None, *,
                               bin_width_v: float | None = None,
                               plateau_half_width_v: float | None = None,
                               minimum_hold_s: float = 1e-9,
                               minimum_separation_v: float = .02) -> tuple[float, float]:
        """Find separated histogram peaks supported by continuous plateaus."""
        samples = np.asarray(volts, dtype=float)
        axis = np.arange(samples.size, dtype=float) if times is None else np.asarray(times, dtype=float)
        finite = samples[np.isfinite(samples)]
        if finite.size < 8:
            raise ValueError("Waveform has too few finite samples to classify logic levels.")
        bottom, top = float(np.min(finite)), float(np.max(finite))
        span = top - bottom
        if span < minimum_separation_v:
            raise ValueError("No two separated voltage levels are established.")
        if bin_width_v is not None and (not math.isfinite(bin_width_v) or bin_width_v <= 0):
            raise ValueError("Histogram bin width must be positive.")
        bin_count = (min(4096, max(2, math.ceil(span / bin_width_v))) if bin_width_v is not None
                     else int(np.clip(np.sqrt(finite.size), 32, 512)))
        counts, edges = np.histogram(finite, bins=bin_count, range=(bottom, top))
        half_width = plateau_half_width_v if plateau_half_width_v is not None else edges[1] - edges[0]
        if not math.isfinite(half_width) or half_width <= 0 or not math.isfinite(minimum_hold_s) or minimum_hold_s < 0:
            raise ValueError("Invalid histogram plateau settings.")
        boundaries = np.r_[0, np.flatnonzero(counts[1:] != counts[:-1]) + 1, counts.size]
        peaks = []
        for first, end in zip(boundaries[:-1], boundaries[1:]):
            population = counts[first]
            if (not population or (first > 0 and counts[first - 1] > population)
                    or (end < counts.size and counts[end] > population)):
                continue
            peaks.append((int(population), (edges[first] + edges[end]) / 2))

        def level(in_region) -> float:
            candidates = sorted((peak for peak in peaks if in_region(peak[1])), reverse=True)
            confirmed = []
            for population, center in candidates:
                if confirmed and population < confirmed[0][0]:
                    break
                inside = np.isfinite(samples) & (np.abs(samples - center) <= half_width)
                transitions = np.flatnonzero(np.diff(np.r_[False, inside, False]))
                starts, ends = transitions[::2], transitions[1::2]
                durations = axis[ends - 1] - axis[starts]
                valid = (ends - starts >= 2) & (durations >= minimum_hold_s)
                if np.any(valid):
                    values = np.concatenate([samples[start:end] for start, end in zip(starts[valid], ends[valid])])
                    confirmed.append((population, float(np.max(durations[valid])), float(np.median(values))))
            confirmed.sort(reverse=True)
            if not confirmed or (len(confirmed) > 1 and confirmed[0][:2] == confirmed[1][:2]):
                raise ValueError("A voltage plateau is missing or ambiguous in the measurement window.")
            return confirmed[0][2]

        low = level(lambda center: center <= bottom + .4 * span)
        high = level(lambda center: center >= bottom + .6 * span)
        if high - low < minimum_separation_v:
            raise ValueError("Top and Base do not meet the required separation.")
        return low, high

    def _hysteresis_state(self) -> np.ndarray:
        y = self.waveform.volts
        lo, hi = self.logic_thresholds or (self.v_low + .3 * (self.v_high - self.v_low),
                                          self.v_low + .7 * (self.v_high - self.v_low))
        state = np.empty(y.size, dtype=bool)
        current = bool(y[0] >= (lo + hi) / 2)
        for i, value in enumerate(y):
            if value >= hi:
                current = True
            elif value <= lo:
                current = False
            state[i] = current
        return state

    def _deglitch(self, state: np.ndarray) -> np.ndarray:
        """Absorb complete high/low runs shorter than tSP into their neighbours."""
        clean = state.copy()
        min_samples = max(1, int(np.ceil(self.glitch_seconds / self.waveform.dt)))
        changed = True
        while changed:
            changed = False
            starts = np.r_[0, np.flatnonzero(clean[1:] != clean[:-1]) + 1]
            ends = np.r_[starts[1:], clean.size]
            for pos, (start, end) in enumerate(zip(starts, ends)):
                if end - start >= min_samples or pos == 0 or pos == len(starts) - 1:
                    continue
                if clean[starts[pos - 1]] == clean[starts[pos + 1]]:
                    clean[start:end] = clean[starts[pos - 1]]
                    changed = True
                    break
        return clean

    def edges(self) -> list[Edge]:
        if self._edges_cache is not None:
            return self._edges_cache
        changes = np.flatnonzero(self.state[1:] != self.state[:-1]) + 1
        result: list[Edge] = []
        for index in changes:
            direction = "rise" if self.state[index] else "fall"
            result.append(Edge(index, self._interpolated_crossing(index, self.v_mid), direction))
        self._edges_cache = result
        self._edge_indices = [edge.index for edge in result]
        return self._edges_cache

    def _interpolated_crossing(self, index: int, level: float) -> float:
        y, x = self.waveform.volts, self.waveform.time
        left = max(0, index - 3)
        right = min(y.size - 1, index + 3)
        segment = y[left:right + 1] - level
        crossings = np.flatnonzero(segment[:-1] * segment[1:] <= 0)
        if crossings.size:
            i = left + int(crossings[-1] if self.state[index] else crossings[0])
            dy = y[i + 1] - y[i]
            if dy != 0:
                return float(x[i] + (level - y[i]) * (x[i + 1] - x[i]) / dy)
        return float(x[index])

    def logic_at(self, index: int) -> bool:
        return bool(self.state[max(0, min(index, self.state.size - 1))])

    @staticmethod
    def _robust_level(samples: np.ndarray, fallback: float) -> float:
        """Return a plateau level without letting ringing move the reference.

        The raw samples are intentionally retained for overshoot/undershoot,
        but the reference rail must come from the settled population.  A
        trimmed median is stable when a capture contains a few ringing peaks,
        narrow spikes, or a non-monotonic edge.
        """
        finite = np.asarray(samples, dtype=float)
        finite = finite[np.isfinite(finite)]
        if finite.size < 3:
            return float(fallback)
        lower, upper = np.quantile(finite, (0.20, 0.80))
        core = finite[(finite >= lower) & (finite <= upper)]
        return float(np.median(core if core.size else finite))

    def rail_levels(self) -> tuple[float, float]:
        """Return the histogram-derived Vlow/Vhigh rails used by all timing."""
        return self.v_low, self.v_high

    def edge_time(self, edge: Edge, fraction: float) -> float:
        """Return a fractional logic-swing crossing on a deglitched edge."""
        level = self.v_low + fraction * (self.v_high - self.v_low)
        return self.edge_time_at_level(edge, level)

    def edge_time_at_level(self, edge: Edge, level: float) -> float:
        crossing = self.crossing_at_level(edge, level)
        return crossing if crossing is not None else float("nan")

    def logic_at_time(self, timestamp: float) -> bool | None:
        if timestamp < self.waveform.time[0] or timestamp > self.waveform.time[-1]:
            return None
        return self.logic_at(int(np.searchsorted(self.waveform.time, timestamp, side="right")) - 1)

    def crossing_at_level(self, edge: Edge, level: float) -> float | None:
        key = (edge.index, edge.direction, level)
        if key not in self._crossings:
            self._crossings[key] = self._find_crossing(edge, level)
        return self._crossings[key]

    def _find_crossing(self, edge: Edge, level: float) -> float | None:
        """Return a voltage crossing belonging to the deglitched edge.

        The raw waveform can have threshold crossings from a short tSP spike.
        The edge index is produced only after run-length deglitching; select a
        direction-correct crossing on the appropriate side of that index so a
        spike cannot become the requested timing point.  Custom VIH/VIL limits
        can therefore drive all timing cursors directly.
        """
        y, x = self.waveform.volts, self.waveform.time
        span = max(4, int(np.ceil(3 * self.glitch_seconds / self.waveform.dt)))
        start, end = max(0, edge.index - span), min(y.size - 1, edge.index + span)
        indices = self._edge_indices
        index = bisect_left(indices, edge.index)
        if index and indices[index - 1] < edge.index:
            start = max(start, (indices[index - 1] + edge.index) // 2)
        if index + 1 < len(indices):
            end = min(end, (edge.index + indices[index + 1]) // 2)
        before, after = y[start:end], y[start + 1:end + 1]
        if edge.direction == "rise":
            candidates = np.flatnonzero((before < level) & (after >= level)) + start
            want_before = level <= self.v_mid
        else:
            candidates = np.flatnonzero((before > level) & (after <= level)) + start
            want_before = level >= self.v_mid
        if not candidates.size:
            return None
        side = candidates[candidates < edge.index] if want_before else candidates[candidates >= edge.index]
        if side.size:
            # Pick the transition nearest the deglitched mid-level edge.
            i = int(side[-1] if want_before else side[0])
        else:
            i = int(candidates[np.argmin(np.abs(candidates - edge.index))])
        dy = y[i + 1] - y[i]
        return float(x[i] if dy == 0 else x[i] + (level - y[i]) * (x[i + 1] - x[i]) / dy)


@dataclass(frozen=True)
class I2CEvent:
    kind: str
    start: float
    end: float
    segment: int
    value: int | None = None
    direction: str | None = None
    complete: bool = True

    @property
    def label(self) -> str:
        if not self.complete:
            return f"{self.kind} Incomplete"
        if self.kind == "ADDRESS":
            return f"ADDR 0x{self.value:02X} {self.direction}"
        if self.kind == "DATA":
            return f"0x{self.value:02X}"
        return self.kind


class I2CDecoder:
    """Decode I2C frames on the shared time axis, including partial segments."""

    def __init__(self, scl: SignalCleaner, sda: SignalCleaner) -> None:
        self.scl, self.sda = scl, sda

    def decode_events(self) -> list[I2CEvent]:
        clock_edges = self.scl.edges()
        rises = [edge.time for edge in clock_edges if edge.direction == "rise"]
        falls = [edge.time for edge in clock_edges if edge.direction == "fall"]
        boundaries = [edge for edge in self.sda.edges()
                      if self.scl.logic_at_time(edge.time)]
        events = []
        active = False
        segment = 0
        end_of_record = min(float(self.scl.waveform.time[-1]), float(self.sda.waveform.time[-1]))
        for index, boundary in enumerate(boundaries):
            if boundary.direction == "rise":
                if active:
                    events.append(I2CEvent("STOP", boundary.time, boundary.time, segment))
                active = False
                continue
            segment += 1
            kind = "R.START" if active else "START"
            active = True
            events.append(I2CEvent(kind, boundary.time, boundary.time, segment))
            next_boundary = boundaries[index + 1] if index + 1 < len(boundaries) else None
            end = next_boundary.time if next_boundary else end_of_record
            times = [timestamp for timestamp in rises if boundary.time < timestamp < end]
            if next_boundary and times and not any(times[-1] < fall < end for fall in falls):
                times.pop()  # SCL rose to prepare the following START or STOP.
            bits = [self.sda.logic_at_time(timestamp) for timestamp in times]
            for offset in range(0, len(bits), 9):
                payload = bits[offset:offset + 8]
                name = "ADDRESS" if offset == 0 else "DATA"
                if len(payload) < 8 or any(bit is None for bit in payload):
                    events.append(I2CEvent(name, times[offset], end, segment, complete=False))
                    break
                value = sum(int(bit) << (7 - bit_index) for bit_index, bit in enumerate(payload))
                direction = ("Read" if value & 1 else "Write") if offset == 0 else None
                events.append(I2CEvent(name, times[offset], times[offset + 7], segment,
                                       value >> 1 if offset == 0 else value, direction))
                if offset + 8 < len(bits) and bits[offset + 8] is not None:
                    ack = "NACK" if bits[offset + 8] else "ACK"
                    timestamp = times[offset + 8]
                    events.append(I2CEvent(ack, timestamp, timestamp, segment))
                else:
                    events.append(I2CEvent("ACK/NACK", times[offset + 7], end, segment, complete=False))
            if not times:
                events.append(I2CEvent("ADDRESS", boundary.time, end, segment, complete=False))
        return events

    def decode(self) -> tuple[str, list[int], float, float]:
        """Compatibility result for callers that expect a complete first frame."""
        events = self.decode_events()
        start = next((event for event in events if event.kind == "START"), None)
        stop = next((event for event in events if event.kind == "STOP"), None)
        address = next((event for event in events if event.kind == "ADDRESS" and event.complete), None)
        if not start or not stop or not address:
            raise ValueError("No complete I2C frame with START, address, and STOP.")
        bits = []
        for event in events:
            if event.start > stop.start or not event.complete:
                continue
            if event.kind in {"ADDRESS", "DATA"}:
                value = (event.value << 1) | (event.direction == "Read") if event.kind == "ADDRESS" else event.value
                bits.extend((value >> bit) & 1 for bit in range(7, -1, -1))
            elif event.kind in {"ACK", "NACK"}:
                bits.append(int(event.kind == "NACK"))
        return f"0x{address.value:02X}", bits, start.start, stop.end


class TimingAnalyzer:
    def __init__(self, cleaner: SignalCleaner) -> None:
        self.cleaner = cleaner
        self.edges = cleaner.edges()

    @staticmethod
    def _minimum(values: Iterable[float]) -> float | None:
        items = [v for v in values if v >= 0]
        return min(items) if items else None

    @staticmethod
    def i2c_clock_frequency(scl: SignalCleaner, sda: SignalCleaner) -> Metric:
        """Return the nominal I²C clock rate from valid data-clock periods.

        A whole captured frame also contains bus-idle time, START/repeated
        START/STOP sequencing and possibly a slave-held SCL-low interval.
        Those intervals do not describe the configured SCL rate.  Build a
        period population only inside the transaction, reject periods that
        cross a control condition, then reject long low phases/periods caused
        by clock stretching.  The remaining median is stable without making
        a single short noisy period decide the report frequency.
        """
        rises = [edge for edge in scl.edges() if edge.direction == "rise"]
        falls = [edge for edge in scl.edges() if edge.direction == "fall"]
        controls = [edge for edge in sda.edges() if scl.logic_at(edge.index)]
        starts = [edge for edge in controls if edge.direction == "fall"]
        if not starts:
            return Metric("Frequency", None, "Hz")
        frame_start = starts[0].time
        stops = [edge for edge in controls if edge.direction == "rise" and edge.time > frame_start]
        if not stops:
            return Metric("Frequency", None, "Hz")
        frame_stop = stops[0].time
        transaction_rises = [edge for edge in rises if frame_start < edge.time < frame_stop]
        if len(transaction_rises) < 2:
            return Metric("Frequency", None, "Hz")

        cycles: list[tuple[float, float, float, float]] = []
        for first, second in zip(transaction_rises, transaction_rises[1:]):
            # The start/repeated-start/stop high phase is not a data clock.
            if any(first.time <= event.time <= second.time for event in controls):
                continue
            fall = next((edge for edge in falls if first.time < edge.time < second.time), None)
            if fall is None:
                continue
            period, low_time = second.time - first.time, second.time - fall.time
            if period > 0 and low_time > 0:
                cycles.append((period, low_time, first.time, second.time))
        if not cycles:
            return Metric("Frequency", None, "Hz")

        def settled_baseline(samples: np.ndarray) -> float:
            # The shortest stable majority represents a free-running clock;
            # long tails are idle gaps or stretching, not rate variation.
            cap = float(np.quantile(samples, .60))
            core = samples[samples <= cap]
            return float(np.median(core if core.size else samples))

        periods = np.asarray([cycle[0] for cycle in cycles], dtype=float)
        lows = np.asarray([cycle[1] for cycle in cycles], dtype=float)
        nominal_period = settled_baseline(periods)
        nominal_low = settled_baseline(lows)
        # Permit normal threshold/sampling tolerance, but not the extended
        # SCL-low period of device clock stretching or protocol gaps.
        max_period = max(nominal_period * 1.25, nominal_period + 4 * scl.waveform.dt)
        max_low = max(nominal_low * 1.25, nominal_low + 4 * scl.waveform.dt)
        valid = [cycle for cycle in cycles if cycle[0] <= max_period and cycle[1] <= max_low]
        if not valid:
            return Metric("Frequency", None, "Hz")
        used_period = float(np.median([cycle[0] for cycle in valid]))
        representative = min(valid, key=lambda cycle: abs(cycle[0] - used_period))
        return Metric("Frequency", 1.0 / used_period, "Hz", representative[2], representative[3])

    def signal_metrics(self, exclude_falling_ranges: Iterable[tuple[float, float]] = (),
                       voltage_thresholds: tuple[float, float] | None = None,
                       *, detect_pedestals: bool = False) -> dict[str, Metric]:
        """Measure a waveform using ``(VIL, VIH)`` timing thresholds.

        With no override, retain the conventional 30/70 % logic-swing levels.
        An I2C custom-spec table may provide absolute VIL/VIH values through
        Falling/Rising Ringback, respectively; those levels then define high,
        low, rise and fall timing as well as the ringback exclusion region.
        """
        rises = [e for e in self.edges if e.direction == "rise"]
        falls = [e for e in self.edges if e.direction == "fall"]
        default_low = self.cleaner.v_low + .3 * (self.cleaner.v_high - self.cleaner.v_low)
        default_high = self.cleaner.v_low + .7 * (self.cleaner.v_high - self.cleaner.v_low)
        vil, vih = voltage_thresholds or (default_low, default_high)
        if not (np.isfinite(vil) and np.isfinite(vih) and vil <= vih):
            raise ValueError("Timing thresholds require finite VIL <= VIH values.")
        observed_min = float(np.min(self.cleaner.waveform.volts))
        observed_max = float(np.max(self.cleaner.waveform.volts))
        if vil < observed_min or vih > observed_max:
            raise ValueError(
                f"Timing thresholds {vil:g}/{vih:g} V are outside the observed "
                f"signal range {observed_min:g}…{observed_max:g} V."
            )
        at_vil = lambda edge: self.cleaner.edge_time_at_level(edge, vil)
        at_vih = lambda edge: self.cleaner.edge_time_at_level(edge, vih)
        # A threshold crossing at a record edge can collapse to the same
        # sampled time at both levels.  Such a zero-duration candidate is not
        # a measurable rise/fall and produces a blank scope capture centered
        # outside the actual transition.  Keep only finite, ordered crossings.
        def timed(name, spans, levels, select):
            candidates = tuple(interval_metric(name, start, end, *levels) for start, end in spans
                               if math.isfinite(start) and math.isfinite(end) and end > start)
            if not candidates:
                return Metric(name, None, "s")
            result = select(candidates, key=lambda candidate: candidate.value)
            return Metric(name, result.value, "s", result.cursor_start, result.cursor_end,
                          *levels, candidates=candidates, roundoff=result.roundoff)

        rise_times = ((at_vil(edge), at_vih(edge)) for edge in rises)
        fall_times = ((at_vih(edge), at_vil(edge)) for edge in falls)
        pairs = tuple(zip(self.edges, self.edges[1:]))
        high = ((at_vih(first), at_vih(second)) for first, second in pairs if first.direction == "rise")
        low = ((at_vil(first), at_vil(second)) for first, second in pairs if first.direction == "fall")
        periods = []
        for first, second in zip(rises, rises[1:]):
            start, end = (at_vil(first), at_vil(second)) if vil == vih else (first.time, second.time)
            if math.isfinite(start) and math.isfinite(end) and end > start:
                periods.append(interval_metric("Period", start, end))
        frequency = Metric("Frequency", None, "Hz")
        if periods:
            period = float(np.median([item.value for item in periods]))
            representative = min(periods, key=lambda item: abs(item.value - period))
            frequency = Metric("Frequency", 1 / period, "Hz", representative.cursor_start,
                               representative.cursor_end,
                               roundoff=max(item.roundoff for item in periods) / period ** 2)
        metrics = {
            "frequency": frequency,
            "high": timed("High time", high, (vih, vih), min),
            "low": timed("Low time", low, (vil, vil), min),
            "rise": timed("Rise time", rise_times, (vil, vih), max),
            "fall": timed("Fall time", fall_times, (vih, vil), max),
        }
        if vil == vih:
            for key in ("rise", "fall"):
                metrics[key].reason = "Rise/fall time requires two distinct thresholds."
        if detect_pedestals:
            # A pulse that crosses VIL while a deglitched-low plateau remains
            # low (or crosses VIH while a high plateau remains high) is not a
            # valid I2C transition.  It is nevertheless a tSP-relevant
            # pedestal and must be reported independently of ringing extrema.
            metrics.update(self._pedestal_metrics(vil, vih))
        metrics.update(self._ringing_metrics(tuple(exclude_falling_ranges), vil, vih))
        return metrics

    def _pedestal_metrics(self, vil: float, vih: float) -> dict[str, Metric]:
        """Return the worst sustained VIL/VIH excursion inside a logic rail.

        The deglitched state deliberately ignores short analog pulses.  Look
        back at the raw samples within each *settled* state run to find pulses
        that cross the input threshold for longer than tSP, but return before a
        valid 30/70 logic transition.  Keeping both threshold crossings
        strictly inside one state run prevents a normal rise/fall from being
        misclassified as a pedestal.
        """
        y, x, state = self.cleaner.waveform.volts, self.cleaner.waveform.time, self.cleaner.state

        def crossing(index: int, level: float) -> float:
            """Interpolate the crossing between sample ``index`` and +1."""
            left, right = float(y[index]), float(y[index + 1])
            if right == left:
                return float(x[index])
            return float(x[index] + (level - left) * (x[index + 1] - x[index]) / (right - left))

        def candidates(run_start: int, run_end: int, threshold: float,
                       above: bool) -> list[tuple[float, float, float, float]]:
            """Return (severity, duration, start, end) for closed raw spans."""
            mask = y[run_start:run_end] > threshold if above else y[run_start:run_end] < threshold
            starts = np.flatnonzero(mask & np.r_[True, ~mask[:-1]]) + run_start
            ends = np.flatnonzero(mask & np.r_[~mask[1:], True]) + run_start + 1
            found: list[tuple[float, float, float, float]] = []
            for start, end in zip(starts, ends):
                # A threshold run touching the state boundary is the ordinary
                # transition into/out of this rail, not a pedestal.
                if start <= run_start or end >= run_end:
                    continue
                start_time, end_time = crossing(int(start - 1), threshold), crossing(int(end - 1), threshold)
                duration = end_time - start_time
                if duration > self.cleaner.glitch_seconds:
                    samples = y[int(start):int(end)]
                    severity = float(np.max(samples) if above else np.min(samples))
                    found.append((severity, duration, start_time, end_time))
            return found

        starts = np.r_[0, np.flatnonzero(state[1:] != state[:-1]) + 1]
        ends = np.r_[starts[1:], state.size]
        low_events: list[tuple[float, float, float, float]] = []
        high_events: list[tuple[float, float, float, float]] = []
        for run_start, run_end in zip(starts, ends):
            if bool(state[run_start]):
                high_events.extend(candidates(int(run_start), int(run_end), vih, above=False))
            else:
                low_events.extend(candidates(int(run_start), int(run_end), vil, above=True))

        result: dict[str, Metric] = {}
        if low_events:
            peak, duration, start, end = max(low_events, key=lambda item: (item[0], item[1]))
            result["vlow_pedestal"] = Metric("Vlow pedestal", peak, "V", start, end, horizontal_level=vil)
        if high_events:
            trough, duration, start, end = min(high_events, key=lambda item: (item[0], -item[1]))
            result["vhigh_pedestal"] = Metric("Vhigh pedestal", trough, "V", start, end, horizontal_level=vih)
        return result

    def _ringing_metrics(self, exclude_falling_ranges: tuple[tuple[float, float], ...],
                         vil: float, vih: float) -> dict[str, Metric]:
        """Measure analog extrema only after their digital edge has settled.

        ``Overshoot`` and ``Undershoot`` are the maximum/minimum physical
        levels of the High/Low plateaux.  In particular they must never use a
        sample still inside a VIH/VIL transition.  Ringback uses the same
        plateau windows and requires an excursion to leave *and return to* a
        robust High/Low reference level.
        """
        y, x = self.cleaner.waveform.volts, self.cleaner.waveform.time
        low_mean, high_mean = self.cleaner.rail_levels()
        logic_swing = max(abs(high_mean - low_mean), 1e-6)
        # This band represents a returned rail, rather than an exact one-sample
        # equality to a mean line.  It absorbs normal capture noise but remains
        # far below a genuine ringing excursion.
        high_samples, low_samples = y[self.cleaner.state], y[~self.cleaner.state]
        noise = max(
            float(np.median(np.abs(high_samples - high_mean))) if high_samples.size else 0.0,
            float(np.median(np.abs(low_samples - low_mean))) if low_samples.size else 0.0,
        )
        return_band = max(0.01 * logic_swing, 3.0 * noise, 1e-3)

        def overlaps_ack_nack(start_index: int, end_index: int) -> bool:
            """Reject a whole ringing window that touches ACK/NACK bit 9."""
            start_time, end_time = x[start_index], x[min(end_index, x.size - 1)]
            return any(start_time <= protected_end and end_time >= protected_start
                       for protected_start, protected_end in exclude_falling_ranges)
        high_plateaux: list[tuple[int, int]] = []
        low_plateaux: list[tuple[int, int]] = []
        for edge, next_edge in zip(self.edges, self.edges[1:]):
            # The ACK/NACK response occupies bit 9. Its bus release can look
            # exactly like falling-edge ringback; it is protocol activity, not
            # an analog ringing candidate, so do not use that low interval.
            # Define every analog value with both transition boundaries.
            # Rise: after current edge reaches VIH until the following fall
            # reaches VIH.  Fall: after VIL until the following rise reaches
            # VIL.  This removes the full rise/fall interval from Overshoot,
            # Undershoot and both Ringback searches.
            if edge.direction == "rise":
                window_start = self.cleaner.edge_time_at_level(edge, vih)
                window_end = self.cleaner.edge_time_at_level(next_edge, vih)
            else:
                window_start = self.cleaner.edge_time_at_level(edge, vil)
                window_end = self.cleaner.edge_time_at_level(next_edge, vil)
            if not math.isfinite(window_start) or not math.isfinite(window_end):
                continue
            start = int(np.searchsorted(x, window_start, side="right"))
            end = int(np.searchsorted(x, window_end, side="left"))
            if end - start >= 3:
                if edge.direction == "rise" or not overlaps_ack_nack(start, end):
                    (high_plateaux if edge.direction == "rise" else low_plateaux).append((start, end))

        def extreme(window: tuple[int, int], find_max: bool) -> tuple[float, int] | None:
            start, end = window
            if end <= start:
                return None
            region = y[start:end]
            offset = int(np.argmax(region) if find_max else np.argmin(region))
            index = start + offset
            return float(y[index]), index

        def returned_extreme(window: tuple[int, int], find_max: bool,
                             mean_level: float) -> tuple[float, int] | None:
            """Find an excursion extremum that leaves and returns to its mean.

            A static level below High mean (or above Low mean) is not ringing.
            The excursion must be bounded on both sides by samples that have
            returned to the relevant mean line. Windows are already trimmed
            outside rise/fall time before this routine is called.
            """
            start, end = window
            region = y[start:end]
            returned = region >= mean_level - return_band if find_max else region <= mean_level + return_band
            outside = region > mean_level + return_band if find_max else region < mean_level - return_band
            starts = np.flatnonzero(outside & np.r_[True, ~outside[:-1]])
            stops = np.flatnonzero(outside & np.r_[~outside[1:], True]) + 1
            candidates: list[tuple[float, int]] = []
            for run_start, run_stop in zip(starts, stops):
                # A ring must have settled on its rail before and after the
                # excursion.  The return band makes that definition robust to
                # sampling noise without letting a static offset count.
                if (run_start == 0 or run_stop == region.size or
                        not returned[:run_start].any() or not returned[run_stop:].any()):
                    continue
                run = region[run_start:run_stop]
                offset = int(np.argmax(run) if find_max else np.argmin(run))
                candidates.append((float(run[offset]), start + int(run_start + offset)))
            if not candidates:
                return None
            return (max if find_max else min)(candidates, key=lambda item: item[0])

        overshoots: list[tuple[float, int]] = []
        rising_ringbacks: list[tuple[float, int]] = []
        for window in high_plateaux:
            peak = extreme(window, True)
            if peak is None:
                continue
            overshoots.append(peak)
        for window in high_plateaux:
            # Rising Ringback is a trough that returns to High mean.
            trough = returned_extreme(window, False, high_mean)
            if trough is not None:
                rising_ringbacks.append(trough)
        undershoots: list[tuple[float, int]] = []
        falling_ringbacks: list[tuple[float, int]] = []
        for window in low_plateaux:
            trough = extreme(window, False)
            if trough is None:
                continue
            undershoots.append(trough)
        for window in low_plateaux:
            # Falling Ringback is a peak that returns to Low mean.
            peak = returned_extreme(window, True, low_mean)
            if peak is not None:
                falling_ringbacks.append(peak)

        def make_metric(name: str, candidates: list[tuple[float, int]], choose_max: bool,
                        reference: float | None = None) -> Metric:
            if not candidates:
                return Metric(name, None, "V")
            level, index = (max if choose_max else min)(candidates, key=lambda item: item[0])
            timestamp = float(x[index])
            # Value is the physical peak/trough level, matching the example
            # workbook's voltage columns and allowing a true horizontal cursor.
            return Metric(name, level, "V", timestamp, timestamp, level, reference)

        return {
            "overshoot": make_metric("Overshoot", overshoots, True),
            "rise_ringback": make_metric("Rising ringback", rising_ringbacks, False),
            "undershoot": make_metric("Undershoot", undershoots, False),
            "fall_ringback": make_metric("Falling ringback", falling_ringbacks, True),
        }

    @staticmethod
    def _bounds(items: list[tuple[float, float, float]]) -> tuple[float, float] | None:
        if not items:
            return None
        _, start, end = min(items, key=lambda item: item[0])
        return start, end

    @staticmethod
    def stimulus_data_timing(scl: SignalCleaner, sda: SignalCleaner, method: str,
                             expected: tuple[tuple[int, int], ...], start: float,
                             thresholds: dict[str, tuple[float, float]]) -> Metric:
        """Measure specified bit transitions even if their timing breaks decode."""
        setup = method == "data_setup"
        name = "tSU:DAT" if setup else "tHD:DAT"
        scl_low, _ = thresholds[scl.waveform.source]
        sda_low, sda_high = thresholds[sda.waveform.source]
        rises = [edge for edge in scl.edges() if edge.direction == "rise" and edge.time > start]
        falls = [edge for edge in scl.edges() if edge.direction == "fall"]
        fall_times = [edge.time for edge in falls]
        data_edges = sda.edges()
        candidates = []
        for clock, value in expected:
            if clock > len(rises):
                continue
            sampled = rises[clock - 1]
            after = bisect_right(fall_times, sampled.time)
            if setup:
                if not after:
                    continue
                clock_edge = sampled
                left = max(start, falls[after - 1].time)
                right = falls[after].time if after < len(falls) else min(scl.waveform.time[-1], sda.waveform.time[-1])
            else:
                if after >= len(falls):
                    continue
                clock_edge = falls[after]
                left = sampled.time
                right = rises[clock].time if clock < len(rises) else min(scl.waveform.time[-1], sda.waveform.time[-1])
            direction = "rise" if value else "fall"
            transitions = [edge for edge in data_edges if edge.direction == direction and left < edge.time < right]
            if len(transitions) != 1:
                continue
            level = (sda_high if value else sda_low) if setup else (sda_low if value else sda_high)
            data_time = sda.crossing_at_level(transitions[0], level)
            clock_time = scl.crossing_at_level(clock_edge, scl_low)
            if data_time is not None and clock_time is not None:
                candidates.append(interval_metric(name, data_time, clock_time, level, scl_low) if setup
                                  else interval_metric(name, clock_time, data_time, scl_low, level))
        reason = None if len(candidates) == len(expected) else "Missing or ambiguous crossing for an expected stimulus bit."
        if not candidates:
            return Metric(name, None, "s", reason=reason)
        result = min(candidates, key=lambda item: (item.value, item.cursor_start))
        return Metric(name, result.value, "s", result.cursor_start, result.cursor_end,
                      result.horizontal_level, result.reference_level, reason=reason,
                      candidates=tuple(candidates), roundoff=result.roundoff)

    def i2c_metrics(self, scl: SignalCleaner, sda: SignalCleaner,
                    data_windows: Iterable[tuple[float, float]] | None = None, *,
                    timing_thresholds: dict[str, tuple[float, float]] | None = None,
                    ack_times: tuple[float, ...] | None = None,
                    protocol_events: list[I2CEvent] | None = None) -> dict[str, Metric]:
        windows = tuple(data_windows) if data_windows is not None else None
        thresholds = timing_thresholds or {}
        def levels(cleaner: SignalCleaner) -> tuple[float, float]:
            swing = cleaner.v_high - cleaner.v_low
            return thresholds.get(cleaner.waveform.source, (cleaner.v_low + .3 * swing, cleaner.v_low + .7 * swing))

        scl_low, scl_high = levels(scl)
        sda_low, sda_high = levels(sda)
        scl_edges, sda_edges = scl.edges(), sda.edges()
        rises = [edge for edge in scl_edges if edge.direction == "rise"]
        falls = [edge for edge in scl_edges if edge.direction == "fall"]
        entries: dict[str, list[Metric]] = {name: [] for name in ("su_sta", "hd_sta", "su_sto", "hd_dat", "su_dat")}
        names = {"su_sta": "tSU:STA", "hd_sta": "tHD:STA", "su_sto": "tSU:STO",
                 "hd_dat": "tHD:DAT", "su_dat": "tSU:DAT"}

        def record(key, first, second, first_level, second_level) -> None:
            if first is not None and second is not None:
                entries[key].append(interval_metric(names[key], first, second, first_level, second_level))

        rise_times = [edge.time for edge in rises]
        fall_times = [edge.time for edge in falls]
        if protocol_events is None:
            protocol_events = I2CDecoder(scl, sda).decode_events()
        boundaries = {event.start: event.kind for event in protocol_events
                      if event.kind in {"START", "R.START", "STOP"}}
        def qualified(timestamp: float) -> bool:
            return ack_times is None or any(abs(timestamp - ack) <= scl.waveform.dt / 2 for ack in ack_times)

        for change in sda_edges:
            high = scl.logic_at_time(change.time)
            if high is None:
                continue
            next_rise = bisect_right(rise_times, change.time)
            next_fall = bisect_right(fall_times, change.time)
            if high:
                previous_rise = rises[next_rise - 1] if next_rise else None
                boundary = boundaries.get(change.time)
                if boundary in {"START", "R.START"}:
                    if next_fall < len(falls):
                        record("hd_sta", sda.crossing_at_level(change, sda_low),
                               scl.crossing_at_level(falls[next_fall], scl_high), sda_low, scl_high)
                    if boundary == "R.START" and previous_rise:
                        record("su_sta", scl.crossing_at_level(previous_rise, scl_high),
                               sda.crossing_at_level(change, sda_high), scl_high, sda_high)
                elif boundary == "STOP" and previous_rise:
                    record("su_sto", scl.crossing_at_level(previous_rise, scl_high),
                           sda.crossing_at_level(change, sda_low), scl_high, sda_low)
                continue
            if windows is not None and not any(start <= change.time <= end for start, end in windows):
                continue
            if next_rise < len(rises) and qualified(rises[next_rise].time):
                level = sda_high if change.direction == "rise" else sda_low
                record("su_dat", sda.crossing_at_level(change, level),
                       scl.crossing_at_level(rises[next_rise], scl_low), level, scl_low)
            held = bisect_left(rise_times, falls[next_fall - 1].time) if next_fall else 0
            if held and qualified(rise_times[held - 1]):
                level = sda_low if change.direction == "rise" else sda_high
                record("hd_dat", scl.crossing_at_level(falls[next_fall - 1], scl_low),
                       sda.crossing_at_level(change, level), scl_low, level)

        result = {}
        for key, candidates in entries.items():
            if not candidates:
                result[key] = Metric(names[key], None, "s", reason="No event with both required threshold crossings.")
                continue
            representative = min(candidates, key=lambda item: (item.value, item.cursor_start))
            result[key] = Metric(representative.name, representative.value, "s", representative.cursor_start,
                                 representative.cursor_end, representative.horizontal_level,
                                 representative.reference_level, candidates=tuple(candidates),
                                 roundoff=representative.roundoff)
        return result
