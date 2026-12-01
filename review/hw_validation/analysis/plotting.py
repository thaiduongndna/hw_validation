from ..core.dependencies import *
from ..core.models import *
from dataclasses import replace

class WaveformPlotter:
    """Persist one self-contained waveform picture for every reported value."""

    MAX_POINTS = 2_500
    PLOT_DPI = 110
    @staticmethod
    def _save_figure(fig, destination: Path, dpi: int) -> None:
        """Atomically replace a PNG, including on most open image viewers."""
        destination = destination.expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f".{destination.stem}.{uuid.uuid4().hex}.tmp.png")
        try:
            fig.savefig(str(temporary), dpi=dpi, format="png")
            # os.replace overwrites an existing destination instead of relying
            # on the image viewer to release it first. Retry short OneDrive /
            # antivirus locks before reporting a real failure.
            for attempt in range(4):
                try:
                    os.replace(temporary, destination)
                    return
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(.25 * (attempt + 1))
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _time_limits(metric: Metric, minimum_span: float = 500e-9,
                     clock_cleaner: "SignalCleaner | None" = None) -> tuple[float, float] | None:
        if metric.cursor_start is None:
            return None
        end = metric.cursor_end if metric.cursor_end is not None else metric.cursor_start
        center = (metric.cursor_start + end) / 2
        span = max(abs(end - metric.cursor_start) * 5, minimum_span)
        if clock_cleaner is not None:
            rises = [edge.time for edge in clock_cleaner.edges() if edge.direction == "rise"]
            periods = np.diff(rises)
            if periods.size:
                # Pair timing plots need surrounding bus context, rather than
                # an isolated edge. Tight timing values use a proportionally
                # smaller CLK view; ordinary values retain three cycles.
                timing_value = metric.value if metric.value is not None else float("inf")
                clock_cycles = (.5 if timing_value < 50e-9 else 1.0 if timing_value < 100e-9
                                else 2.0 if timing_value < 200e-9 else 3.0)
                span = max(span, clock_cycles * float(np.median(periods)))
        return center - span / 2, center + span / 2

    @classmethod
    def _samples(cls, waveform: Waveform, limits: tuple[float, float] | None,
                 preserve_time: float | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if limits is None:
            start, end = 0, waveform.time.size
        else:
            start = max(0, int(np.searchsorted(waveform.time, limits[0], side="left")))
            end = min(waveform.time.size, int(np.searchsorted(waveform.time, limits[1], side="right")))
        if end - start < 2:
            start, end = 0, waveform.time.size
        count = end - start
        if count <= cls.MAX_POINTS:
            indices = np.arange(start, end)
        else:
            # A uniform sparse sample can silently omit a narrow ringback
            # spike. Retain min and max of every time bucket instead, which
            # displays the envelope while remaining much faster than plotting
            # the full acquisition.
            bucket_count = cls.MAX_POINTS // 2
            bounds = np.linspace(start, end, bucket_count + 1, dtype=int)
            extrema: list[int] = []
            for bucket_start, bucket_end in zip(bounds[:-1], bounds[1:]):
                if bucket_end <= bucket_start:
                    continue
                segment = waveform.volts[bucket_start:bucket_end]
                extrema.extend((bucket_start + int(np.argmin(segment)),
                                bucket_start + int(np.argmax(segment))))
            indices = np.array(sorted(set(extrema)), dtype=int)
        # Keep the measured extremum even when plotting a million-sample
        # record with decimation. Without this, a correct horizontal cursor can
        # appear not to touch the rendered waveform.
        if preserve_time is not None:
            event_index = int(np.clip(np.searchsorted(waveform.time, preserve_time), start, end - 1))
            if event_index > start and abs(waveform.time[event_index - 1] - preserve_time) < abs(waveform.time[event_index] - preserve_time):
                event_index -= 1
            indices = np.unique(np.append(indices, event_index))
        return waveform.time[indices], waveform.volts[indices], indices

    @staticmethod
    def _draw_cursors(axis, metric: Metric, scale: float) -> None:
        if metric.cursor_start is not None:
            axis.axvline(metric.cursor_start * scale, color="#008000", linewidth=1.1, label="cursor 1")
        if metric.cursor_end is not None and metric.cursor_end != metric.cursor_start:
            axis.axvline(metric.cursor_end * scale, color="#d62728", linewidth=1.1, label="cursor 2")
        if metric.horizontal_level is not None:
            axis.axhline(metric.horizontal_level, color="#9467bd", linewidth=1.1,
                         linestyle="--", label="horizontal cursor")
        if metric.reference_level is not None and metric.reference_level != metric.horizontal_level:
            axis.axhline(metric.reference_level, color="#d62728", linewidth=1.1,
                         linestyle=":", label="reference")

    @classmethod
    def _draw_waveform(cls, axis, waveform: Waveform, cleaner: "SignalCleaner", metric: Metric,
                       scale: float, color: str, label: str, limits: tuple[float, float] | None) -> None:
        times, volts, indices = cls._samples(waveform, limits, metric.cursor_start)
        # Use the same samples for raw and reconstructed logic.
        axis.plot(times * scale, volts, color=color, linewidth=.75, label=label)
        if cleaner is not None:
            axis.step(waveform.time[indices] * scale,
                      np.where(cleaner.state[indices], cleaner.v_high, cleaner.v_low),
                      where="post", color=color, alpha=.30, linewidth=.55, linestyle="--")
        cls._draw_cursors(axis, metric, scale)
        axis.grid(True, alpha=.25)
        axis.set_ylabel("V", rotation=0, labelpad=10)
        axis.legend(loc="best", fontsize=7)

    @classmethod
    def save(cls, waveform: Waveform, cleaner: "SignalCleaner | None", metric: Metric, destination: Path) -> None:
        # Show the whole capture for peak/ringback plots; cursor-local crops
        # are only appropriate for a time interval measurement.
        limits = (None if metric.horizontal_level is not None and metric.cursor_start == metric.cursor_end
                  else cls._time_limits(metric))
        span = (limits[1] - limits[0]) if limits else np.ptp(waveform.time)
        scale, time_unit = (1e6, "µs") if span >= 2e-6 else (1e9, "ns")
        fig, axis = plt.subplots(figsize=(8, 3.4), constrained_layout=True)
        cls._draw_waveform(axis, waveform, cleaner, metric, scale, "#1f77b4", waveform.source, limits)
        value_text = "N/A" if metric.value is None else f"{metric.value * cls._display_factor(metric.unit):.5g} {cls._display_unit(metric.unit)}"
        axis.set_title(f"{waveform.source} — {metric.name}: {value_text}")
        axis.set_xlabel(f"Time ({time_unit})")
        cls._save_figure(fig, destination, cls.PLOT_DPI)
        plt.close(fig)

    @classmethod
    def save_amplitude_zoom(cls, waveform: Waveform, cleaner: "SignalCleaner", metric: Metric,
                            destination: Path) -> None:
        """Save a readable multi-pulse view around a voltage peak/trough."""
        if metric.cursor_start is None:
            return
        rises = [edge.time for edge in cleaner.edges() if edge.direction == "rise"]
        periods = np.diff(rises) if len(rises) > 1 else np.array([])
        # ±1.5 periods exposes about three I2C clocks. The lower bound avoids
        # an unhelpfully tight plot when record resolution is very high.
        half_span = max(750e-9, 1.5 * float(np.median(periods)) if periods.size else 0.0)
        limits = (metric.cursor_start - half_span, metric.cursor_start + half_span)
        span = limits[1] - limits[0]
        scale, time_unit = (1e6, "µs") if span >= 2e-6 else (1e9, "ns")
        fig, axis = plt.subplots(figsize=(8, 3.4), constrained_layout=True)
        cls._draw_waveform(axis, waveform, cleaner, metric, scale, "#1f77b4", waveform.source, limits)
        value_text = "N/A" if metric.value is None else f"{metric.value:.5g} V"
        axis.set_title(f"{waveform.source} — {metric.name} zoom: {value_text}")
        axis.set_xlabel(f"Time ({time_unit})")
        cls._save_figure(fig, destination, cls.PLOT_DPI)
        plt.close(fig)

    @staticmethod
    def _amplitude_zoom_limits(cleaner: "SignalCleaner", metric: Metric) -> tuple[float, float] | None:
        """Return the same multi-pulse window used by amplitude zoom plots."""
        if metric.cursor_start is None:
            return None
        rises = [edge.time for edge in cleaner.edges() if edge.direction == "rise"]
        periods = np.diff(rises) if len(rises) > 1 else np.array([])
        half_span = max(750e-9, 1.5 * float(np.median(periods)) if periods.size else 0.0)
        return metric.cursor_start - half_span, metric.cursor_start + half_span

    @staticmethod
    def save_pair(scl_waveform: Waveform, scl_cleaner: "SignalCleaner",
                  sda_waveform: Waveform, sda_cleaner: "SignalCleaner",
                  metric: Metric, destination: Path, endpoint: str, *,
                  marker_channels: tuple[str | None, str | None] | None = None) -> None:
        """Plot both physical signals for timing values that span SCL and SDA."""
        limits = WaveformPlotter._time_limits(metric, clock_cleaner=scl_cleaner)
        span = (limits[1] - limits[0]) if limits else max(np.ptp(scl_waveform.time), np.ptp(sda_waveform.time))
        scale, time_unit = (1e6, "µs") if span >= 2e-6 else (1e9, "ns")
        fig, axes = plt.subplots(2, 1, sharex=True, figsize=(8, 5.2), constrained_layout=True)
        time_metric = replace(metric, horizontal_level=None, reference_level=None) if marker_channels else metric
        WaveformPlotter._draw_waveform(axes[0], scl_waveform, scl_cleaner, time_metric, scale,
                                       "#1f77b4", f"{endpoint} SCL ({scl_waveform.source})", limits)
        WaveformPlotter._draw_waveform(axes[1], sda_waveform, sda_cleaner, time_metric, scale,
                                       "#ff7f0e", f"{endpoint} SDA ({sda_waveform.source})", limits)
        if marker_channels:
            by_source = {scl_waveform.source: axes[0], sda_waveform.source: axes[1]}
            for channel, level, color in zip(marker_channels, (metric.horizontal_level, metric.reference_level),
                                             ("#008000", "#d62728")):
                if channel in by_source and level is not None:
                    by_source[channel].axhline(level, color=color, linestyle=":", linewidth=1)
        value_text = "N/A" if metric.value is None else f"{metric.value * WaveformPlotter._display_factor(metric.unit):.5g} {WaveformPlotter._display_unit(metric.unit)}"
        fig.suptitle(f"{endpoint} — {metric.name}: {value_text}")
        axes[1].set_xlabel(f"Time ({time_unit})")
        WaveformPlotter._save_figure(fig, destination, WaveformPlotter.PLOT_DPI)
        plt.close(fig)

    @staticmethod
    def save_general(waveforms: dict[str, Waveform], destination: Path, title: str = "General overview — CH1 to CH4") -> None:
        """One overview image containing all acquired waveforms."""
        selected = [waveforms[source] for source in sorted(waveforms)]
        if not selected:
            return
        total_span = max(np.ptp(waveform.time) for waveform in selected)
        scale, time_unit = (1e6, "µs") if total_span >= 2e-6 else (1e9, "ns")
        fig, axes = plt.subplots(len(selected), 1, sharex=True, figsize=(9, 7), constrained_layout=True)
        if len(selected) == 1:
            axes = [axes]
        colors = {"CH1": "#1f77b4", "CH2": "#ff7f0e", "CH3": "#2ca02c", "CH4": "#d62728"}
        for axis, waveform in zip(axes, selected):
            times, volts, _ = WaveformPlotter._samples(waveform, None)
            axis.plot(times * scale, volts, linewidth=.7, color=colors.get(waveform.source, None), label=waveform.source)
            axis.set_ylabel("V", rotation=0, labelpad=10)
            axis.grid(True, alpha=.25)
            axis.legend(loc="best", fontsize=7)
        fig.suptitle(title)
        axes[-1].set_xlabel(f"Time ({time_unit})")
        WaveformPlotter._save_figure(fig, destination, WaveformPlotter.PLOT_DPI)
        plt.close(fig)

    @classmethod
    def save_i2c_decode(cls, scl: Waveform, scl_cleaner: "SignalCleaner",
                        sda: Waveform, sda_cleaner: "SignalCleaner", address: str,
                        bits: list[int], frame_start: float, frame_stop: float,
                        destination: Path, protocol: str = "I2C") -> None:
        """Save a bus-level overview annotated with decoded I2C/I3C SDR bits."""
        clock_rises = [edge for edge in scl_cleaner.edges()
                       if edge.direction == "rise" and frame_start < edge.time < frame_stop]
        periods = np.diff([edge.time for edge in clock_rises])
        frequency_text = "Frequency: N/A"
        if periods.size:
            frequency = 1.0 / float(np.median(periods))
            frequency_text = (f"Frequency: {frequency / 1e6:.3f} MHz" if frequency >= 1e6
                              else f"Frequency: {frequency / 1e3:.3f} kHz")
        padding = max(500e-9, float(np.median(periods)) if periods.size else 0.0)
        limits = (frame_start - padding, frame_stop + padding)
        span = limits[1] - limits[0]
        scale, time_unit = (1e6, "µs") if span >= 2e-6 else (1e9, "ns")
        fig, axes = plt.subplots(3, 1, sharex=True, figsize=(11, 6.2), constrained_layout=True,
                                 gridspec_kw={"height_ratios": [3, .55, 3]})
        neutral = Metric(f"{protocol} decode", None, "s")
        cls._draw_waveform(axes[0], scl, scl_cleaner, neutral, scale, "#1f77b4", f"SCL ({scl.source})", limits)
        cls._draw_waveform(axes[2], sda, sda_cleaner, neutral, scale, "#ff7f0e", f"SDA ({sda.source})", limits)
        decode_axis = axes[1]
        decode_axis.set_ylim(-1, 1)
        decode_axis.set_yticks([])
        decode_axis.grid(False)
        for spine in decode_axis.spines.values():
            spine.set_visible(False)
        decode_axis.patch.set_visible(False)
        decode_axis.set_ylabel("Decode", rotation=0, labelpad=22, fontsize=8)
        sda_edges = sda_cleaner.edges()
        start_events = [edge.time for edge in sda_edges
                        if edge.direction == "fall" and scl_cleaner.logic_at(edge.index)
                        and frame_start <= edge.time <= frame_stop]
        stop_events = [edge.time for edge in sda_edges
                       if edge.direction == "rise" and scl_cleaner.logic_at(edge.index)
                       and frame_start <= edge.time <= frame_stop]
        if not start_events:
            start_events = [frame_start]
        if not stop_events:
            stop_events = [frame_stop]
        # First falling-SDA event is START; each subsequent falling-SDA event
        # while SCL is high is a repeated START by the I2C definition.
        for index, event_time in enumerate(start_events):
            event_label = "START" if index == 0 else "REPEATED START"
            for axis in (axes[0], decode_axis, axes[2]):
                axis.axvline(event_time * scale, color="#008000", linewidth=1.1, linestyle="--")
            decode_axis.annotate(event_label, xy=(event_time * scale, 0), xycoords="data",
                                 xytext=(2, 0), textcoords="offset points", rotation=0,
                                 color="#008000", fontsize=6, ha="left", va="center", annotation_clip=False)
        for event_time in stop_events:
            for axis in (axes[0], decode_axis, axes[2]):
                axis.axvline(event_time * scale, color="#d62728", linewidth=1.1, linestyle="--")
            decode_axis.annotate("STOP", xy=(event_time * scale, 0), xycoords="data",
                                 xytext=(-2, 0), textcoords="offset points", rotation=0,
                                 color="#d62728", fontsize=6, ha="right", va="center", annotation_clip=False)
        period = float(np.median(periods)) if periods.size else max(1e-9, (frame_stop - frame_start) / max(1, len(bits)))
        full_bytes = min(len(bits), len(clock_rises)) // 9
        palette = ("#d4a70b", "#00a6b2", "#7e22ce", "#d97706")
        for byte_number in range(full_bytes):
            first_bit = byte_number * 9
            byte_bits = bits[first_bit:first_bit + 8]
            byte_value = sum(bit << (7 - position) for position, bit in enumerate(byte_bits))
            start = clock_rises[first_bit].time - period * .45
            end = clock_rises[first_bit + 8].time + period * .45
            if byte_number == 0:
                direction = "R" if byte_bits[7] else "W"
                label = f"Addr[{direction}]: {address.replace('0x', '').upper()}"
            else:
                label = f"Data: {byte_value:02X}"
            color = palette[byte_number % len(palette)]
            center = (start + end) * scale / 2
            decode_axis.text(center, 0, label, color="#111111", fontsize=8, ha="center", va="center",
                             bbox={"boxstyle": "round,pad=0.28", "facecolor": color,
                                   "edgecolor": color, "linewidth": 1.1})
            ack = bits[first_bit + 8]
            decode_axis.text((end + period * .10) * scale, 0, "NACK" if ack else "ACK",
                             color=color, fontsize=6, ha="center", va="center")
        fig.suptitle(f"I2C bus decode — slave {address}  •  {frequency_text}")
        axes[2].set_xlabel(f"Time ({time_unit})")
        cls._save_figure(fig, destination, cls.PLOT_DPI)
        plt.close(fig)

    @staticmethod
    def _display_factor(unit: str) -> float:
        return {"s": 1e9, "Hz": 1e-3}.get(unit, 1.0)

    @staticmethod
    def _display_unit(unit: str) -> str:
        return {"s": "ns", "Hz": "kHz"}.get(unit, unit)


class RawSocketScpi:
    """Minimal TCP/4000 SCPI transport used if VXI-11 is unavailable.

    Tek MSO6 instruments expose raw SCPI on port 4000 independently of their
    VXI-11 RPC service.  This adapter deliberately mirrors only the VISA
    methods consumed by :class:`TekMSO64`, including IEEE-block waveform and
    hardcopy transfers.
    """

    def __init__(self, host: str, port: int = 4000) -> None:
        self._socket = socket.create_connection((host, port), timeout=5)
        self._socket.settimeout(SCOPE_TIMEOUT_MS / 1000)
        self._buffer = bytearray()
        self._lock = threading.RLock()
        self.timeout = SCOPE_TIMEOUT_MS
        self.chunk_size = SCOPE_TRANSFER_CHUNK_BYTES

    def _set_timeout(self) -> None:
        self._socket.settimeout(max(.001, float(self.timeout) / 1000))

    def _recv(self, minimum: int = 1) -> None:
        while len(self._buffer) < minimum:
            packet = self._socket.recv(max(4096, int(self.chunk_size)))
            if not packet:
                raise ConnectionError("Scope closed the raw SCPI socket.")
            self._buffer.extend(packet)

    def _line(self) -> bytes:
        while b"\n" not in self._buffer:
            self._recv(len(self._buffer) + 1)
        end = self._buffer.index(10) + 1
        result = bytes(self._buffer[:end])
        del self._buffer[:end]
        return result

    def _binary_block(self, include_header: bool = False) -> bytes:
        self._recv(2)
        if self._buffer[0] != ord("#"):
            # A non-IEEE response is most often a SCPI error.  Return the
            # whole line so its text is visible to the caller.
            return self._line()
        digits = int(chr(self._buffer[1]))
        self._recv(2 + digits)
        header_end = 2 + digits
        length = int(bytes(self._buffer[2:header_end]).decode("ascii"))
        total = header_end + length
        self._recv(total)
        header = bytes(self._buffer[:header_end])
        payload = bytes(self._buffer[header_end:total])
        del self._buffer[:total]
        # Tek normally sends an optional LF after an IEEE block. Consume it
        # if it arrived with the block, but do not wait for it.
        if self._buffer[:1] == b"\n":
            del self._buffer[:1]
        return header + payload if include_header else payload

    def write(self, command: str) -> None:
        with self._lock:
            self._set_timeout()
            payload = str(command).rstrip("\r\n").encode("ascii", "replace") + b"\n"
            self._socket.sendall(payload)

    def query(self, command: str) -> str:
        with self._lock:
            self.write(command)
            return self._line().decode("ascii", "replace").strip()

    def query_binary_values(self, command: str, *, datatype: str = "b",
                            is_big_endian: bool = False, container=np.ndarray,
                            header_fmt: str = "ieee", expect_termination: bool = False):
        if datatype != "b" or is_big_endian:
            raise ValueError("RawSocketScpi currently supports signed-byte IEEE waveform blocks only.")
        with self._lock:
            self.write(command)
            payload = self._binary_block()
            # ``np.ndarray(values)`` interprets ``values`` as an array shape,
            # not as data.  That made every Raw-SCPI CURVE? request fail with
            # an "array is too big" error even though the scope had returned
            # a valid IEEE binary block.  PyVISA accepts ``np.ndarray`` as the
            # requested container, so mirror that behaviour by returning the
            # converted array directly; preserve alternate containers for
            # callers that explicitly request one.
            values = np.frombuffer(payload, dtype=np.int8)
            return values if container is np.ndarray else container(values)

    def read_raw(self) -> bytes:
        with self._lock:
            return self._binary_block(include_header=True)

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()

    def close(self) -> None:
        try:
            self._socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._socket.close()
