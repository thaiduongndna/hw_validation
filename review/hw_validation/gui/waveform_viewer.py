from ..core.dependencies import *
from ..core.models import *
from ..instruments.tek_mso64 import LocalWaveformSource, TekMSO64
from ..analysis.i2c_timing import I2CDecoder, SignalCleaner, TimingAnalyzer
from ..analysis.plotting import WaveformPlotter
from ..analysis.i2c_results import I2CAnalysis, METRICS, UNIT_SCALE

class WaveformViewer(ttk.Frame):
    """Interactive waveform panel embedded at the bottom of the main GUI."""

    # VDD stays in the internal metric set to resolve I2C thresholds/specs,
    # but is not an operator-facing measurement or plot/capture item.
    SPECS = (("Frequency", "frequency"), ("High time", "high"), ("Low time", "low"),
             ("Rise time", "rise"), ("Fall time", "fall"), ("Overshoot", "overshoot"),
             ("Rising Ringback", "rise_ringback"), ("Undershoot", "undershoot"),
             ("Falling Ringback", "fall_ringback"), ("Vlow pedestal", "vlow_pedestal"),
             ("Vhigh pedestal", "vhigh_pedestal"), ("Clock rise slew", "rise_slew"),
             ("Clock fall slew", "fall_slew"), ("CS setup time", "cs_setup"),
             ("CS hold time", "cs_hold"), ("Data setup time", "data_setup"),
             ("Data hold time", "data_hold"), ("tSU:STA", "su_sta"),
             ("tHD:STA", "hd_sta"), ("tSU:STO", "su_sto"),
             ("tHD:DAT", "hd_dat"), ("tSU:DAT", "su_dat"),
             ("tSLPR", "slpr"), ("VSLPR PK2PK", "vslpr"),
             ("Vmax", "vmax"), ("Vmin", "vmin"), ("VIH min", "vih_min"),
             ("VIL max", "vil_max"), ("Tsetup", "setup"), ("Thold", "hold"),
             ("Monotonic", "monotonic"), ("tIIDLE", "iidle"), ("tTIDLE", "tidle"),
             ("tDPTAR", "dptar"), ("tAPTAR", "aptar"), ("tAPBI", "apbi"),
             ("tABREAK", "abreak"), ("tDBREAK", "dbreak"))
    PROTOCOL_KEYS = {
        "I2C": {"frequency", "high", "low", "overshoot", "rise_ringback", "undershoot", "fall_ringback", "vlow_pedestal", "vhigh_pedestal", "rise", "fall", "su_sta", "hd_sta", "su_sto", "hd_dat", "su_dat"},
        "I3C": {"frequency", "high", "low", "overshoot", "rise_ringback", "undershoot", "fall_ringback", "rise", "fall", "cs_setup", "cs_hold", "data_setup", "data_hold", "hd_dat", "su_dat", "slpr", "vslpr"},
        "SPI": {"frequency", "high", "low", "overshoot", "rise_ringback", "undershoot", "fall_ringback", "rise_slew", "fall_slew", "cs_setup", "cs_hold", "data_setup", "data_hold"},
        "QSPI": {"frequency", "high", "low", "overshoot", "rise_ringback", "undershoot", "fall_ringback", "rise_slew", "fall_slew", "cs_setup", "cs_hold", "data_setup", "data_hold"},
        "JTAG": {"frequency", "overshoot", "rise_ringback", "undershoot", "fall_ringback", "data_setup", "data_hold"},
        "UART": {"overshoot", "rise_ringback", "undershoot", "fall_ringback"},
        "VGA": {"rise", "fall", "overshoot", "rise_ringback", "undershoot", "fall_ringback"},
        "SGPIO": {"frequency", "vmax", "vmin", "vih_min", "vil_max", "rise", "fall", "setup", "hold", "monotonic"},
        "PESTI": {"vmax", "vmin", "vih_min", "vil_max", "rise", "fall", "iidle", "tidle", "dptar", "aptar", "apbi", "abreak", "dbreak"},
    }

    def __init__(self, parent: tk.Misc, scope: TekMSO64 | LocalWaveformSource | None,
                 protocol: str, mapping: dict[str, str],
                 precomputed: tuple[dict[str, Waveform], dict[str, dict[str, Metric]]] | None = None,
                 custom_specs: dict[str, dict[str, tuple[str, float]]] | None = None,
                 *, autoload: bool = True, i2c_analysis: I2CAnalysis | None = None) -> None:
        super().__init__(parent, style="App.TFrame"); self.scope, self.protocol, self.mapping = scope, protocol, mapping
        top_level = self.winfo_toplevel()
        self._plot_scale = float(getattr(top_level, "viewer_scale", 1.0))
        self._waveforms: dict[str, Waveform] = dict(precomputed[0]) if precomputed else {}; self._cleaners: dict[str, SignalCleaner] = {}; self._metrics: dict[str, dict[str, Metric]] = dict(precomputed[1]) if precomputed else {}; self._has_precomputed = precomputed is not None
        self.i2c_analysis = i2c_analysis
        self._i2c_items = {(item.channel or "", item.test.test_id): item
                           for item in i2c_analysis.results} if i2c_analysis else {}
        self._selected_decode = None
        self._decode_artists = {}
        if i2c_analysis:
            self._cleaners = i2c_analysis.cleaners
            self._metrics = {}
            for (source, key), item in self._i2c_items.items():
                self._metrics.setdefault(source, {})[key] = item.metric
        self.custom_specs = {driver: dict(specs) for driver, specs in (custom_specs or {}).items()}
        available = scope.available_channels() if scope else []
        self.channels = {source: tk.BooleanVar(value=source in mapping) for source in
                         dict.fromkeys((*available, *mapping, *self._waveforms))}
        self.decode_var = tk.BooleanVar(value=False)
        self._selected_measurement: tuple[str, str] | None = None
        self._suppress_auto_zoom_once = False
        self._table_entries: dict[str, tuple[str, str, Metric]] = {}
        self._table_row_cells: dict[tuple[str, str], tuple[list[tk.Label], str]] = {}
        self._table_row_order: list[tuple[str, str, Metric]] = []
        self._load_in_progress = False
        self._load_generation = 0
        self._load_result_queue: queue.Queue[tuple[object, ...]] = queue.Queue()
        self._load_poll_scheduled = False
        self._last_load_seconds: float | None = None
        self._last_render_seconds: float | None = None
        self._render_started_at: float | None = None
        self._no_captured_data = False
        # Connecting to an oscilloscope must be cheap and deterministic: it
        # establishes SCPI only.  A record transfer is opt-in through the
        # Load waveform button, which becomes Refresh waveform thereafter.
        self._has_loaded_waveform = precomputed is not None
        self.performance_var = tk.StringVar(value="")
        controls = ttk.Frame(self, padding=10, style="App.TFrame"); controls.pack(fill="x")
        ttk.Label(controls, text="Show channels:", style="Section.TLabel").pack(side="left", padx=(0, 8))
        for source, variable in self.channels.items(): ttk.Checkbutton(controls, text=f"{source} ({mapping.get(source, '—')})", variable=variable, command=self.refresh, style="Use.TCheckbutton").pack(side="left", padx=2)
        if protocol in {"I2C", "I3C", "SPI", "QSPI"}:
            ttk.Checkbutton(controls, text="Decode bus", variable=self.decode_var, command=self._toggle_decode, style="Use.TCheckbutton").pack(side="left", padx=(14, 0))
        action_controls = ttk.Frame(controls, style="App.TFrame")
        action_controls.pack(side="right")
        ttk.Label(controls, textvariable=self.performance_var, style="HeaderSub.TLabel").pack(
            side="right", padx=(0, 12))
        self.load_waveform_button = ttk.Button(
            action_controls,
            text="Refresh waveform" if self._has_loaded_waveform else "Load waveform",
            command=self.reload_waveforms,
            style="Secondary.TButton",
        )
        if self.protocol != "I2C":
            self.load_waveform_button.pack(side="left")
        ttk.Button(action_controls, text="Zoom +", command=lambda: self.zoom(.5), style="Secondary.TButton").pack(side="left", padx=(8, 0))
        ttk.Button(action_controls, text="Zoom -", command=lambda: self.zoom(2.0), style="Secondary.TButton").pack(side="left", padx=(8, 0))
        ttk.Button(action_controls, text="Reset zoom", command=self.reset_zoom, style="Secondary.TButton").pack(side="left", padx=(8, 0))
        # A real split pane lets the user allocate screen area between the
        # waveform and result table instead of being locked to one ratio.
        content = ttk.Panedwindow(self, orient="horizontal", style="App.TPanedwindow"); content.pack(fill="both", expand=True, padx=10, pady=(8, 10)); self._viewer_split = content
        waveform_host = ttk.Frame(content, style="App.TFrame", width=900); self.waveform_host = waveform_host
        table_host = ttk.Frame(content, style="App.TFrame", width=500); table_host.columnconfigure(0, weight=1)
        ttk.Label(table_host, text="Measurement results", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 5))
        columns = ("signal", "spec", "measure", "result")
        # ttk.Treeview only colours an entire row.  A lightweight scrolling
        # grid lets Measure and Result have their own status colours while the
        # descriptive cells remain black.
        self._table_columns = (("Signal", 20, "w"), ("Measurement", 30, "w"),
                               ("Spec", 22, "center"), ("Measure", 23, "center"),
                               ("Result", 12, "center"), ("Reason", 32, "w"))
        header = tk.Frame(table_host, bg="#EEF2FF", highlightbackground="#E0E7FF", highlightthickness=1)
        header.grid(row=1, column=0, columnspan=2, sticky="ew")
        for column, (title, weight, anchor) in enumerate(self._table_columns):
            header.columnconfigure(column, weight=weight)
            header_cell = tk.Label(header, text=title, bg="#EEF2FF", fg="#3730A3", anchor=anchor,
                                   font=("Segoe UI", 10, "bold"), padx=5, pady=4)
            header_cell.grid(row=0, column=column, sticky="ew")
            header_cell.bind("<MouseWheel>", self._scroll_result_table)
        table_host.rowconfigure(1, weight=0); table_host.rowconfigure(2, weight=1)
        self.result_table_canvas = tk.Canvas(table_host, bg="#FFFFFF", highlightthickness=1,
                                              highlightbackground="#E2E8F0", yscrollincrement=20)
        table_scroll = ttk.Scrollbar(table_host, orient="vertical", command=self.result_table_canvas.yview)
        self.result_table_canvas.configure(yscrollcommand=table_scroll.set)
        self.result_table_canvas.grid(row=2, column=0, sticky="nsew"); table_scroll.grid(row=2, column=1, sticky="ns")
        self.result_table_body = tk.Frame(self.result_table_canvas, bg="#FFFFFF")
        self._result_table_window = self.result_table_canvas.create_window((0, 0), window=self.result_table_body, anchor="nw")
        self.result_table_body.bind("<Configure>", self._update_result_table_scroll)
        self.result_table_canvas.bind("<Configure>", self._fit_result_table_width)
        self.result_table_canvas.bind("<MouseWheel>", self._scroll_result_table)
        self.result_table_canvas.bind("<Up>", lambda _event: self._move_table_selection(-1))
        self.result_table_canvas.bind("<Down>", lambda _event: self._move_table_selection(1))
        self.result_loading_label = tk.Label(self.result_table_canvas, text="Loading results…", bg="#FFFFFF",
                                             fg="#475569", font=("Segoe UI", 11, "bold"), padx=14, pady=8)
        content.add(waveform_host, weight=3); content.add(table_host, weight=1)
        self.figure = plt.Figure(figsize=(10.8, 6.4), dpi=100); self.canvas = FigureCanvasTkAgg(self.figure, master=waveform_host); self.canvas.get_tk_widget().pack(fill="both", expand=True); self._full_xlim: tuple[float, float] | None = None; self._zoom_xlim: tuple[float, float] | None = None; self._axes = []; self._span_selectors: list[SpanSelector] = []; self._load_prompt_artist = None
        self.canvas.mpl_connect("draw_event", self._record_render_duration)
        self.canvas.mpl_connect("pick_event", self._select_decode_event)
        self.waveform_loading_label = tk.Label(waveform_host, text="Loading waveform…", bg="#FFFFFF",
                                               fg="#475569", font=("Segoe UI", 12, "bold"), padx=18, pady=10)
        if autoload:
            self.after(50, self.refresh)
        else:
            self.after_idle(self._render_load_prompt)

    def refresh(self, *, rebuild_results: bool = True) -> None:
        # Do not turn a cosmetic interaction (channel/decode checkbox) into
        # an unsolicited multi-channel VISA transfer.  The user explicitly
        # starts the first transfer with Load waveform.
        if not self._has_loaded_waveform:
            self._render_load_prompt()
            return
        selected = [source for source, variable in self.channels.items() if variable.get()]
        if self.protocol == "I2C":
            if rebuild_results:
                self._populate_results_table(selected)
            selected = [source for source in selected if source in self._waveforms]
            if not selected:
                self._render_load_prompt("No valid waveform in this I2C capture.", clear_results=False)
                return
        else:
            if not selected or self._no_captured_data:
                self._render_no_capture(selected)
                return
            missing = any(source not in self._waveforms or source not in self._cleaners
                          or source not in self._metrics for source in selected)
            if missing:
                if not self._load_in_progress:
                    self._start_background_load(selected, rebuild_results)
                return
            if rebuild_results:
                self._populate_results_table(selected)
        waveforms = {source: self._waveforms[source] for source in selected}
        cleaners = self._cleaners
        selected_source, key = self._selected_measurement or (None, None)
        selected_metric = (self._metrics.get(selected_source, {}).get(key)
                           if selected_source and key else None)
        self.figure.clear(); decode_enabled = self.decode_var.get() and self.protocol in {"I2C", "I3C", "SPI", "QSPI"}; rows = len(selected) + int(decode_enabled)
        # I2C/I3C decode is a compact lane between Controller/Master and
        # Target/Slave traces, not a fifth waveform with equal height.
        decode_insert = None
        if decode_enabled and self.protocol in {"I2C", "I3C"}:
            master_sda_index = next((index for index, source in enumerate(selected)
                                     if self._endpoint(source) in {"MASTER", "CONTROLLER"}
                                     and self._signal(source) == "SDA"), None)
            if master_sda_index is not None and master_sda_index + 1 < len(selected):
                decode_insert = master_sda_index + 1
        if decode_insert is not None:
            ratios = [1.0] * rows
            ratios[decode_insert] = .42 if self._plot_scale >= 2.0 else .32
            all_axes = list(self.figure.subplots(rows, 1, sharex=True, squeeze=False,
                                                 gridspec_kw={"height_ratios": ratios}).flat)
            axes = [axis for index, axis in enumerate(all_axes) if index != decode_insert]
            decode_axis = all_axes[decode_insert]
        else:
            all_axes = list(self.figure.subplots(rows, 1, sharex=True, squeeze=False).flat)
            axes = all_axes[:-1] if decode_enabled else all_axes
            decode_axis = all_axes[-1] if decode_enabled else None
        self._axes = all_axes
        self._axis_by_source = dict(zip(selected, axes))
        colors = {"CH1":"#1f77b4", "CH2":"#ff7f0e", "CH3":"#2ca02c", "CH4":"#d62728"}; metrics: dict[str, Metric] = {}
        for axis, source in zip(axes, selected):
            waveform = waveforms[source]
            # The selected table row is the single source of cursor state.
            # Pair timing is intentionally shown on both local waveforms.
            if selected_metric and selected_source and self._show_selected_on(source, selected_source, key):
                metric = selected_metric
            else:
                metric = Metric("No measurement", None, "")
            metrics[source] = metric
            times, volts, _ = WaveformPlotter._samples(waveform, None)
            axis.plot(times * 1e9, volts, color=colors.get(source, "#334155"), linewidth=.65)
            if selected_source and self._show_selected_on(source, selected_source, key):
                self._draw_measurement_markers(axis, source, selected_source, key, metric)
            # Keep both probe identity and the voltage unit in the left margin.
            label_pad = 25 if self._plot_scale >= 2.0 else 13
            axis.set_ylabel(f"{source}\nV", rotation=0, labelpad=label_pad, fontsize=7 * self._plot_scale)
            axis.tick_params(axis="y", labelsize=7 * min(self._plot_scale, 2.0))
            axis.grid(alpha=.25)
            # The probe name remains visible even while a measurement/spec is
            # selected, so every waveform pane is identifiable at a glance.
            axis.text(.004, .88, self.mapping.get(source, source), transform=axis.transAxes,
                      ha="left", va="top", fontsize=6.5 * self._plot_scale, color="#172554",
                      bbox={"boxstyle": "round,pad=.12", "facecolor": "#FFFFFF", "edgecolor": "none", "alpha": .78})
            value = "N/A" if metric.value is None else f"{metric.value * WaveformPlotter._display_factor(metric.unit):.5g} {WaveformPlotter._display_unit(metric.unit)}"
        # Per-channel titles consume too much vertical space in a compact
        # embedded viewer and collide with neighbouring traces when no metric
        # is selected. Keep them only for an explicit measurement.
        for axis in axes:
            axis.set_title("")
        if decode_axis is not None: self._draw_decode(axes, cleaners, decode_axis)
        axes[-1].set_xlabel("Time (ns)"); axes[-1].tick_params(axis="x", bottom=True, labelbottom=True); self.figure.suptitle("")
        left, right = min(waveform.time[0] for waveform in waveforms.values()) * 1e9, max(waveform.time[-1] for waveform in waveforms.values()) * 1e9
        self._full_xlim = (left, right)
        if (selected_metric and self._should_auto_zoom_metric(key, selected_metric)
                and not self._suppress_auto_zoom_once):
            limits = self._measurement_time_limits(selected_source, key, selected_metric)
            if limits:
                self._zoom_xlim = (limits[0] * 1e9, limits[1] * 1e9)
        if self._zoom_xlim:
            for axis in all_axes: axis.set_xlim(*self._zoom_xlim)
        for selector in self._span_selectors:
            selector.disconnect_events()
        # Each actual waveform pane owns a selector.  All selectors call the
        # same handler, which applies the chosen time limits to every channel
        # and to the optional decode lane.
        self._span_selectors = [
            SpanSelector(axis, self._select_zoom_region, "horizontal", useblit=True,
                         props={"facecolor": "#2563EB", "alpha": .18}, interactive=True,
                         drag_from_anywhere=True)
            for axis in axes
        ]
        self.figure.subplots_adjust(left=.085, right=.985, top=.93, bottom=.075, hspace=.34)
        # Reserve a real bottom band for the time axis in the fixed-height
        # viewer.  Without this, the x tick labels are clipped by the canvas.
        axes[-1].set_xlabel("Time (ns)", fontsize=8 * self._plot_scale, labelpad=2)
        axes[-1].tick_params(axis="x", bottom=True, labelbottom=True, labelsize=7 * self._plot_scale)
        self.figure.suptitle("")
        # Keep the compact Decode lane visually attached to its neighbouring
        # Master/Slave traces instead of leaving a large empty band around it.
        left_margin = .105 if self._plot_scale >= 2.0 else .075
        self.figure.subplots_adjust(left=left_margin, right=.99, top=.96, bottom=.22, hspace=.10)
        self._render_started_at = time.perf_counter()
        self.canvas.draw_idle()
        self._suppress_auto_zoom_once = False
        self.after_idle(self._hide_loading_indicators)

    def _start_background_load(self, required: list[str], rebuild_results: bool) -> None:
        """Load full records and calculate metrics off the Tk event thread."""
        self._load_in_progress = True
        self._load_generation += 1
        generation = self._load_generation
        cached_waveforms = dict(self._waveforms)
        cached_cleaners = dict(self._cleaners)
        cached_metrics = {source: dict(metrics) for source, metrics in self._metrics.items()}

        def worker() -> None:
            started = time.perf_counter()
            try:
                if isinstance(self.scope, TekMSO64) and not self.scope.has_captured_waveform():
                    self._load_result_queue.put((
                        generation, {}, {}, {}, time.perf_counter() - started,
                        rebuild_results, None, True,
                    ))
                    return
                for source in required:
                    if source not in cached_waveforms:
                        cached_waveforms[source] = self.scope.read_waveform(source)
                    waveform = cached_waveforms[source]
                    if source not in cached_cleaners:
                        glitch = (GLITCH_SECONDS if self.protocol == "I2C"
                                  else NO_GLITCH_FILTER_SECONDS)
                        cached_cleaners[source] = SignalCleaner(waveform, glitch_seconds=glitch)
                    cleaner = cached_cleaners[source]
                    if source not in cached_metrics:
                        metrics = TimingAnalyzer(cleaner).signal_metrics()
                        swing = cleaner.v_high - cleaner.v_low
                        for metric_key, timing_key in (("rise_slew", "rise"), ("fall_slew", "fall")):
                            timing = metrics[timing_key]
                            metrics[metric_key] = Metric(
                                metric_key.replace("_", " "),
                                .4 * swing / timing.value if timing.value else None,
                                "V/s", timing.cursor_start, timing.cursor_end,
                            )
                        cached_metrics[source] = metrics
                elapsed = time.perf_counter() - started
                # Tk widgets must only be updated from the main thread.  The
                # GUI polls this result queue, so the worker is limited to
                # VISA I/O and NumPy analysis.
                self._load_result_queue.put((
                    generation, cached_waveforms, cached_cleaners, cached_metrics,
                    elapsed, rebuild_results, None, False,
                ))
            except Exception as error:
                self._load_result_queue.put((
                    generation, {}, {}, {}, 0.0, rebuild_results, error, False,
                ))

        threading.Thread(target=worker, daemon=True, name="waveform-loader").start()
        self._schedule_background_load_poll()

    def _schedule_background_load_poll(self) -> None:
        """Schedule one main-thread poll for a waveform worker result."""
        if not self._load_poll_scheduled:
            self._load_poll_scheduled = True
            self.after(25, self._poll_background_load)

    def _poll_background_load(self) -> None:
        """Commit one completed worker job without calling Tk from that worker."""
        self._load_poll_scheduled = False
        try:
            result = self._load_result_queue.get_nowait()
        except queue.Empty:
            if self._load_in_progress:
                self._schedule_background_load_poll()
            return
        self._finish_background_load(*result)
        if self._load_in_progress:
            self._schedule_background_load_poll()

    def _finish_background_load(self, generation: int, waveforms: dict[str, Waveform],
                                cleaners: dict[str, SignalCleaner],
                                metrics: dict[str, dict[str, Metric]],
                                elapsed: float, rebuild_results: bool,
                                 error: Exception | None, no_captured_data: bool = False) -> None:
        """Commit worker results only on Tk's main thread."""
        if generation != self._load_generation:
            return
        self._load_in_progress = False
        if no_captured_data:
            self._no_captured_data = True
            self._waveforms.clear(); self._cleaners.clear(); self._metrics.clear()
            self._last_load_seconds = elapsed
            self.performance_var.set("No captured waveform on scope")
            self._render_no_capture([source for source, variable in self.channels.items() if variable.get()])
            return
        if error is not None:
            LOG.warning("Cannot load waveform into viewer: %s", error)
            self.performance_var.set(f"Load failed: {error}")
            self._hide_loading_indicators()
            return
        self._waveforms = waveforms
        self._cleaners = cleaners
        self._metrics = metrics
        self._last_load_seconds = elapsed
        self._update_performance_text()
        self.refresh(rebuild_results=rebuild_results)

    def _render_no_capture(self, selected: list[str]) -> None:
        """Show labelled, empty channel lanes without attempting a CURVE? read."""
        if not selected:
            self._hide_loading_indicators()
            return
        self.figure.clear()
        axes = list(self.figure.subplots(len(selected), 1, squeeze=False).flat)
        self._axes = axes
        self._axis_by_source = dict(zip(selected, axes))
        self._full_xlim = self._zoom_xlim = None
        self._selected_measurement = None
        for selector in self._span_selectors:
            selector.disconnect_events()
        self._span_selectors = []
        for axis, source in zip(axes, selected):
            label_pad = 25 if self._plot_scale >= 2.0 else 13
            axis.set_ylabel(f"{source}\nV", rotation=0, labelpad=label_pad,
                            fontsize=7 * self._plot_scale)
            axis.set_yticks([]); axis.set_xticks([]); axis.grid(alpha=.18)
            axis.text(.004, .88, self.mapping.get(source, source), transform=axis.transAxes,
                      ha="left", va="top", fontsize=6.5 * self._plot_scale, color="#172554",
                      bbox={"boxstyle": "round,pad=.12", "facecolor": "#FFFFFF",
                            "edgecolor": "none", "alpha": .78})
            axis.text(.5, .5, "No captured waveform", transform=axis.transAxes,
                      ha="center", va="center", fontsize=8 * self._plot_scale, color="#64748B")
        axes[-1].set_xlabel("Time (no acquisition)", fontsize=8 * self._plot_scale, labelpad=2)
        self.figure.subplots_adjust(left=.105 if self._plot_scale >= 2.0 else .075,
                                    right=.99, top=.96, bottom=.16, hspace=.12)
        self._clear_results_table()
        self.canvas.draw_idle()
        self._hide_loading_indicators()

    def _clear_results_table(self) -> None:
        self._table_entries.clear(); self._table_row_cells.clear(); self._table_row_order.clear()
        for child in self.result_table_body.winfo_children():
            child.destroy()
        self._update_result_table_scroll()

    def _record_render_duration(self, _event: object) -> None:
        if self._render_started_at is None:
            return
        self._last_render_seconds = time.perf_counter() - self._render_started_at
        self._render_started_at = None
        self._update_performance_text()

    def _update_performance_text(self) -> None:
        parts = []
        if self._last_load_seconds is not None:
            parts.append(f"Load {self._last_load_seconds:.2f}s")
        if self._last_render_seconds is not None:
            parts.append(f"Render {self._last_render_seconds:.2f}s")
        self.performance_var.set(" | ".join(parts))

    def _show_loading_indicators(self) -> None:
        """Make both busy indicators visible before synchronous analysis starts."""
        # The idle "Press Load waveform" Matplotlib text otherwise remains
        # visible beneath the busy overlay and makes the loading message look
        # clipped or duplicated.
        if self._load_prompt_artist is not None:
            self._load_prompt_artist.set_visible(False)
            self.canvas.draw_idle()
        self.waveform_loading_label.place(relx=.5, rely=.5, anchor="center")
        self.waveform_loading_label.lift()
        self.result_loading_label.place(relx=.5, rely=.5, anchor="center")
        self.result_loading_label.lift()
        self.update_idletasks()

    def _hide_loading_indicators(self) -> None:
        self.waveform_loading_label.place_forget()
        self.result_loading_label.place_forget()
        # Restore the idle prompt if loading failed before a waveform render.
        if self._load_prompt_artist is not None:
            self._load_prompt_artist.set_visible(True)

    def _table_metric_rows(self, source: str) -> list[tuple[str, str]]:
        """Return report-like metrics, expanding I2C data timing by bit."""
        labels = dict(self.SPECS)
        rows: list[tuple[str, str]] = []
        for label, key in self.SPECS:
            if key not in self.PROTOCOL_KEYS[self.protocol]:
                continue
            if self.protocol == "I2C" and key in {"hd_dat", "su_dat"}:
                prefix = "tHD:DAT" if key == "hd_dat" else "tSU:DAT"
                rows.extend(((f"{prefix} Bit 0", f"{key}_bit0"),
                            (f"{prefix} Bit 1", f"{key}_bit1")))
            else:
                rows.append((label, key))
        return rows

    @staticmethod
    def _find_custom_rule(specs: dict[str, dict[str, tuple[str, float]]], role: str,
                          key: str) -> tuple[str, float] | None:
        role_specs = next((values for name, values in specs.items()
                           if name.casefold() == role.casefold()), {})
        return role_specs.get(key)

    def _table_rule(self, source: str, key: str, metric: Metric) -> tuple[str, bool | None]:
        base_key = key.removesuffix("_bit0").removesuffix("_bit1")
        custom = self._find_custom_rule(self.custom_specs, self._endpoint(source), base_key)
        # Keep Frequency informational for every protocol: show its target
        # rate without an inequality and deliberately leave Result as N/A.
        if base_key == "frequency":
            unit = WaveformPlotter._display_unit(metric.unit)
            return ("—" if custom is None else f"{custom[1]:g} {unit}"), None
        if custom is None or metric.value is None:
            unit = WaveformPlotter._display_unit(metric.unit)
            return ("—" if custom is None else f"{custom[0]} {custom[1]:g} {unit}"), None
        # Other report tables express custom timing values in the displayed
        # unit.  Their exact protocol-specific default rule remains in report.
        displayed = metric.value * WaveformPlotter._display_factor(metric.unit)
        passed = displayed <= custom[1] if custom[0] == "<=" else displayed >= custom[1]
        return f"{custom[0]} {custom[1]:g} {WaveformPlotter._display_unit(metric.unit)}", passed

    @staticmethod
    def _metric_text(metric: Metric) -> str:
        if metric.value is None:
            return "N/A"
        return f"{metric.value * WaveformPlotter._display_factor(metric.unit):.5g} {WaveformPlotter._display_unit(metric.unit)}".strip()

    def _populate_results_table(self, sources: list[str]) -> None:
        current = self._selected_measurement
        self._table_entries.clear()
        self._table_row_cells.clear()
        self._table_row_order.clear()
        for child in self.result_table_body.winfo_children():
            child.destroy()
        rows = []
        if self.i2c_analysis:
            for (source, key), item in self._i2c_items.items():
                test, metric = item.test, item.metric
                limits = ", ".join(f"{comparison} {value:g}" for comparison, value in test.limits)
                measured = "—" if metric.value is None else f"{metric.value * UNIT_SCALE[test.unit]:.6g} {test.unit}"
                detail = [item.reason, item.warning]
                if margin := item.timing_margin:
                    detail.append(f"Adjusted margin {margin.adjusted:.4g} {test.unit} at {margin.measured:.6g} "
                                  f"{test.unit} (allowance {margin.allowance:.4g} {test.unit})")
                detail.append(item.timing_margin_note)
                rows.append((source, key, metric, (self.mapping.get(source, source or "—"),
                             f"{test.test_id} ({METRICS[test.method][0]})", limits, measured,
                             "PASS • Warning" if item.near_limit else item.verdict, "\n".join(filter(None, detail)))))
        elif self.protocol != "I2C":
            for source in sources:
                for label, key in self._table_metric_rows(source):
                    metric = self._metrics.get(source, {}).get(key)
                    if metric is None or metric.value is None:
                        continue
                    spec, passed = self._table_rule(source, key, metric)
                    result = "PASS" if passed is True else "FAIL" if passed is False else "—"
                    rows.append((source, key, metric, (self.mapping.get(source, source), label,
                                                       spec, self._metric_text(metric), result, "")))
        colors = {"PASS": "#15803D", "FAIL": "#B91C1C", "INCONCLUSIVE": "#92400E", "PASS • Warning": "#92400E"}
        for row_index, (source, key, metric, values) in enumerate(rows):
            identity = (source, key)
            normal = "#FFFFFF" if row_index % 2 == 0 else "#F8FAFC"
            background = "#EDE9FE" if current == identity else normal
            cells = []
            for column, (value, (_heading, weight, anchor)) in enumerate(zip(values, self._table_columns)):
                self.result_table_body.columnconfigure(column, weight=weight)
                color = colors.get(values[4], "#111827") if column in {3, 4} else "#111827"
                cell = tk.Label(self.result_table_body, text=value, bg=background, fg=color,
                                anchor=anchor, font=("Segoe UI", 9), padx=5, pady=3,
                                wraplength=225 if column == 5 else 0, justify="left")
                cell.grid(row=row_index, column=column, sticky="ew")
                cell.bind("<Button-1>", lambda _event, s=source, k=key, m=metric: self._activate_table_measurement(s, k, m))
                cell.bind("<MouseWheel>", self._scroll_result_table)
                cells.append(cell)
            self._table_entries[f"row-{row_index}"] = (source, key, metric)
            self._table_row_cells[identity] = (cells, normal)
            self._table_row_order.append((source, key, metric))
        self._update_result_table_scroll()

    def _activate_table_measurement(self, source: str, key: str, metric: Metric) -> str:
        """Select a row and retain keyboard focus in the result table."""
        self.result_table_canvas.focus_set()
        self._select_table_measurement(source, key, metric)
        return "break"

    def _move_table_selection(self, step: int) -> str:
        """Move the active result row with the Up/Down arrow keys."""
        if not self._table_row_order:
            return "break"
        identities = [(source, key) for source, key, _metric in self._table_row_order]
        try:
            index = identities.index(self._selected_measurement) if self._selected_measurement else None
        except ValueError:
            index = None
        target_index = (0 if step > 0 else len(identities) - 1) if index is None else max(0, min(len(identities) - 1, index + step))
        if index == target_index:
            return "break"
        source, key, metric = self._table_row_order[target_index]
        self._select_table_measurement(source, key, metric)
        self._reveal_table_row(source, key)
        return "break"

    def _reveal_table_row(self, source: str, key: str) -> None:
        """Keep keyboard-selected rows visible inside the scrolling table."""
        row = self._table_row_cells.get((source, key))
        if not row:
            return
        cells, _background = row
        top = cells[0].winfo_y()
        bottom = top + cells[0].winfo_height()
        view_top = self.result_table_canvas.canvasy(0)
        view_bottom = view_top + self.result_table_canvas.winfo_height()
        if top < view_top:
            self.result_table_canvas.yview_moveto(top / max(1, self.result_table_body.winfo_height()))
        elif bottom > view_bottom:
            self.result_table_canvas.yview_moveto(max(0, bottom - self.result_table_canvas.winfo_height()) / max(1, self.result_table_body.winfo_height()))

    def _select_table_measurement(self, source: str, key: str, metric: Metric) -> None:
        if metric.value is None:
            return
        if self._selected_measurement == (source, key):
            # A second click is an explicit deselection: remove the cursors
            # and return to the normal full-waveform view.
            self._selected_measurement = None
            self._zoom_xlim = None
            self._set_table_selection_visual(None)
            self._update_selected_measurement_view()
            return
        self._selected_measurement = (source, key)
        self._zoom_xlim = None
        self._set_table_selection_visual((source, key))
        if self._selected_decode is not None:
            self._selected_decode = None
            self.refresh(rebuild_results=False)
        else:
            self._update_selected_measurement_view()

    def _set_table_selection_visual(self, selected: tuple[str, str] | None) -> None:
        for identity, (cells, background) in self._table_row_cells.items():
            colour = "#DCEBFA" if identity == selected else background
            for cell in cells:
                cell.configure(bg=colour)

    def _update_selected_measurement_view(self) -> None:
        """Update only cursor artists and x limits; do not recompute/replot data."""
        axes_by_source = getattr(self, "_axis_by_source", {})
        if not axes_by_source:
            self.refresh()
            return
        selected_source, key = self._selected_measurement or (None, None)
        metric = (self._metrics.get(selected_source, {}).get(key)
                  if selected_source and key else None)
        for source, axis in axes_by_source.items():
            for line in tuple(axis.lines):
                if line.get_gid() == "measurement_cursor":
                    line.remove()
            if metric is None or not selected_source or not self._show_selected_on(source, selected_source, key):
                continue
            self._draw_measurement_markers(axis, source, selected_source, key, metric)
        if metric and self._should_auto_zoom_metric(key, metric):
            limits = self._measurement_time_limits(selected_source, key, metric)
            self._zoom_xlim = (limits[0] * 1e9, limits[1] * 1e9) if limits else None
        else:
            self._zoom_xlim = None
        target_limits = self._zoom_xlim or self._full_xlim
        if target_limits:
            for axis in self._axes:
                axis.set_xlim(*target_limits)
        self.canvas.draw_idle()

    def _draw_measurement_markers(self, axis, source: str, selected_source: str,
                                  key: str | None, metric: Metric) -> None:
        item = self._i2c_items.get((selected_source, key))
        if item and item.clock_channel:
            first = source == item.marker_channels[0]
            timestamp = metric.cursor_start if first else metric.cursor_end
            voltage = metric.horizontal_level if first else metric.reference_level
            color = "#008000" if first else "#DC2626"
            if timestamp is not None:
                axis.axvline(timestamp * 1e9, color=color, gid="measurement_cursor")
            if voltage is not None:
                axis.axhline(voltage, color=color, linestyle=":", gid="measurement_cursor")
        else:
            if metric.horizontal_level is not None:
                axis.axhline(metric.horizontal_level, color="#7E22CE", gid="measurement_cursor")
            if metric.reference_level is not None and metric.reference_level != metric.horizontal_level:
                axis.axhline(metric.reference_level, color="#DC2626", linestyle=":", gid="measurement_cursor")
            if metric.horizontal_level is None or metric.cursor_start != metric.cursor_end or item:
                for timestamp, color in ((metric.cursor_start, "#008000"), (metric.cursor_end, "#DC2626")):
                    if timestamp is not None:
                        axis.axvline(timestamp * 1e9, color=color, gid="measurement_cursor")

    @staticmethod
    def _should_auto_zoom_metric(key: str | None, metric: Metric) -> bool:
        """Amplitude-limit rows retain the complete waveform context."""
        base_key = (key or "").removesuffix("_bit0").removesuffix("_bit1")
        return (base_key not in {"overshoot", "undershoot", "rise_ringback", "fall_ringback"}
                and metric.cursor_start is not None)

    def _measurement_time_limits(self, source: str | None, key: str | None,
                                 metric: Metric) -> tuple[float, float] | None:
        """Use two/three local SCL cycles for I2C pair-timing context."""
        item = self._i2c_items.get((source, key))
        if item and item.clock_channel in self._cleaners:
            return WaveformPlotter._time_limits(metric, clock_cleaner=self._cleaners[item.clock_channel])
        base_key = (key or "").removesuffix("_bit0").removesuffix("_bit1")
        i2c_pair_timings = {"su_sta", "hd_sta", "su_sto", "su_dat", "hd_dat"}
        if self.protocol == "I2C" and source and base_key in i2c_pair_timings:
            endpoint = self._endpoint(source)
            local_scl = next((candidate for candidate in self.mapping
                              if self._endpoint(candidate) == endpoint and self._signal(candidate) == "SCL"), None)
            cleaner = self._cleaners.get(local_scl) if local_scl else None
            if cleaner is not None:
                return WaveformPlotter._time_limits(metric, clock_cleaner=cleaner)
        return WaveformPlotter._time_limits(metric)

    def _toggle_decode(self) -> None:
        """Redraw the decode lane in full-view without losing row selection."""
        self._zoom_xlim = None
        self._suppress_auto_zoom_once = True
        # Yield to Tk once so the control toggles and Loading overlays paint
        # before Matplotlib rebuilds the decode layout for full raw waveforms.
        self._show_loading_indicators()
        self.after_idle(lambda: self.refresh(rebuild_results=False))

    def _update_result_table_scroll(self, _event: tk.Event | None = None) -> None:
        self.result_table_canvas.configure(scrollregion=self.result_table_canvas.bbox("all"))

    def _fit_result_table_width(self, event: tk.Event) -> None:
        self.result_table_canvas.itemconfigure(self._result_table_window, width=event.width)

    def _scroll_result_table(self, event: tk.Event) -> str:
        steps = int(event.delta / 120)
        if steps:
            self.result_table_canvas.yview_scroll(-steps, "units")
        return "break"

    def _show_selected_on(self, source: str, selected_source: str, key: str | None) -> bool:
        if source == selected_source:
            return True
        if self.protocol == "I2C":
            item = self._i2c_items.get((selected_source, key))
            return item is not None and source == item.clock_channel
        pair_keys = {"su_sta", "hd_sta", "su_sto", "hd_dat", "su_dat",
                     "hd_dat_bit0", "hd_dat_bit1", "su_dat_bit0", "su_dat_bit1",
                     "data_setup", "data_hold", "cs_setup", "cs_hold"}
        return bool(key in pair_keys and self._endpoint(source) == self._endpoint(selected_source))

    def reload_waveforms(self) -> None:
        """Acquire the newest records from the active scope or local folder.

        The viewer's cached Waveform objects are deliberately discarded here.
        Consequently, each enabled channel is read again from the current
        oscilloscope acquisition or from the current .dat files, rather than
        merely redrawing the previous frame.
        """
        if self.scope is None:
            self._render_load_prompt("Connect to a source, then load waveform.")
            return
        app = self.winfo_toplevel()
        if isinstance(self.scope, TekMSO64) and (getattr(app, "_other_runs", 0)
                or getattr(app, "_i2c_cancel", None) is not None or self.scope.capture_id is not None):
            self.performance_var.set("Scope is busy. Refresh after the measurement finishes.")
            return
        self._has_loaded_waveform = True
        self.load_waveform_button.configure(text="Refresh waveform", state="normal")
        self._waveforms.clear(); self._cleaners.clear(); self._metrics.clear(); self._has_precomputed = False
        self._no_captured_data = False
        # Invalidate an older worker so Refresh always commits only the latest
        # complete acquisition, never a record already being downloaded.
        self._load_generation += 1
        self._load_in_progress = False
        self._selected_measurement = None
        self._zoom_xlim = None
        self._show_loading_indicators()
        # Let the overlay render before potentially slow VISA/file reads.
        self.after_idle(self.refresh)

    def clear_waveform_source(self) -> None:
        """Reset this panel after Disconnect without retaining stale data."""
        self.scope = None
        self.i2c_analysis = None
        self._i2c_items.clear()
        self._clear_results_table()
        self._waveforms.clear(); self._cleaners.clear(); self._metrics.clear()
        self._has_precomputed = False; self._has_loaded_waveform = False
        self._no_captured_data = False
        self._selected_measurement = None; self._zoom_xlim = None; self._full_xlim = None
        self.load_waveform_button.configure(text="Load waveform", state="disabled")
        self._render_load_prompt("Disconnected. Connect to a source, then load waveform.")

    def _render_load_prompt(self, message: str = "", *, clear_results: bool = True) -> None:
        """Show an idle panel without starting a scope/local-file transfer."""
        if not self.winfo_exists():
            return
        self._hide_loading_indicators()
        if clear_results:
            self._clear_results_table()
        if not message:
            message = ("Run a measurement to load the I2C capture." if self.protocol == "I2C"
                       else "Press Load waveform to read the current frame.")
        self.performance_var.set(message)
        self.figure.clear()
        axis = self.figure.add_subplot(111)
        axis.set_axis_off()
        self._load_prompt_artist = axis.text(
            .5, .5, message, transform=axis.transAxes, ha="center", va="center",
            color="#475569", fontsize=11 * min(self._plot_scale, 1.5), fontweight="bold",
        )
        self._axes = []
        self.canvas.draw_idle()

    def zoom(self, factor: float) -> None:
        if not self._full_xlim: return
        current = self._zoom_xlim or self._full_xlim; center = (current[0] + current[1]) / 2; span = max((current[1] - current[0]) * factor, 1e-6)
        full_span = self._full_xlim[1] - self._full_xlim[0]; span = min(span, full_span)
        self._zoom_xlim = (max(self._full_xlim[0], center - span / 2), min(self._full_xlim[1], center + span / 2))
        for axis in self._axes: axis.set_xlim(*self._zoom_xlim)
        self.canvas.draw_idle()

    def reset_zoom(self) -> None:
        self._zoom_xlim = None
        # Clear the translucent drag-selection rectangles as well as the time
        # limits, otherwise an old selection looks active after returning to
        # the complete waveform.
        for selector in self._span_selectors:
            selector.clear()
        if self._full_xlim:
            for axis in self._axes: axis.set_xlim(*self._full_xlim)
            self.canvas.draw_idle()

    def _select_zoom_region(self, left: float, right: float) -> None:
        """Drag across any waveform to zoom to exactly the selected time span."""
        if not self._full_xlim or abs(right - left) <= 0:
            return
        self._zoom_xlim = (max(self._full_xlim[0], min(left, right)), min(self._full_xlim[1], max(left, right)))
        for axis in self._axes:
            axis.set_xlim(*self._zoom_xlim)
        self.canvas.draw_idle()

    def _signal(self, source: str) -> str:
        """Last word is SCL/SDA/CLK/etc.; preceding words identify endpoint."""
        return self.mapping.get(source, "").upper().split()[-1] if self.mapping.get(source) else ""

    def _endpoint(self, source: str) -> str:
        parts = self.mapping.get(source, "").split()
        return " ".join(parts[:-1]).upper()

    def _shared_pair_metric(self, source: str, key: str) -> Metric | None:
        """Show an endpoint's SDA/data-to-clock measurement on both channels."""
        if key not in {"su_sta", "hd_sta", "su_sto", "hd_dat", "su_dat", "data_setup", "data_hold", "cs_setup", "cs_hold"}:
            return None
        signal, endpoint = self._signal(source), self._endpoint(source)
        if signal not in {"SCL", "CLK", "TCK", "SDA", "MOSI", "MISO", "IO0", "IO1", "IO2", "IO3", "TDI", "TMS", "TDO", "CS"}:
            return None
        for candidate, candidate_metrics in self._metrics.items():
            if candidate == source or self._endpoint(candidate) == endpoint:
                metric = candidate_metrics.get(key)
                if metric and metric.value is not None:
                    return metric
        return None

    def _paired_metric(self, source: str, key: str, cleaners: dict[str, SignalCleaner]) -> Metric | None:
        """Common CS/data timing used by SPI, QSPI and JTAG report columns."""
        names = {self._signal(item): source for source, item in self.mapping.items()}
        clock_source = names.get("CLK") or names.get("TCK") or names.get("SCL")
        if not clock_source or clock_source not in cleaners:
            return None
        clock_edges = [edge for edge in cleaners[clock_source].edges() if edge.direction == "rise"]
        if key in {"cs_setup", "cs_hold"} and names.get("CS") == source:
            cs_edges = cleaners[source].edges()
            starts = [edge for edge in cs_edges if edge.direction == "fall"]
            stops = [edge for edge in cs_edges if edge.direction == "rise"]
            if not starts or not stops or not clock_edges: return Metric(key, None, "s")
            start, stop = starts[0].time, next((edge.time for edge in stops if edge.time > starts[0].time), None)
            if stop is None: return Metric(key, None, "s")
            inside = [edge for edge in clock_edges if start < edge.time < stop]
            if not inside: return Metric(key, None, "s")
            return Metric(key, (inside[0].time - start) if key == "cs_setup" else (stop - inside[-1].time), "s", start if key == "cs_setup" else inside[-1].time, inside[0].time if key == "cs_setup" else stop)
        if key in {"data_setup", "data_hold"} and self._signal(source) in {"MOSI", "MISO", "IO0", "IO1", "IO2", "IO3", "TDI", "TMS", "TDO"}:
            edges = cleaners[source].edges(); entries = []
            for clock in clock_edges:
                candidates = [edge for edge in edges if (edge.time <= clock.time if key == "data_setup" else edge.time >= clock.time)]
                if candidates:
                    edge = candidates[-1] if key == "data_setup" else candidates[0]
                    value = clock.time - edge.time if key == "data_setup" else edge.time - clock.time
                    entries.append((value, edge.time if key == "data_setup" else clock.time, clock.time if key == "data_setup" else edge.time))
            best = min(entries, default=None, key=lambda item: item[0])
            return Metric(key, best[0] if best else None, "s", *(best[1:] if best else (None, None)))
        return None

    def _draw_decode(self, axes, cleaners: dict[str, SignalCleaner], decode_axis) -> None:
        self._decode_artists.clear()
        if self.protocol == "I2C" and self.i2c_analysis:
            for index, event in enumerate(self.i2c_analysis.events):
                left, right = event.start * 1e9, event.end * 1e9
                if right > left:
                    decode_axis.axvspan(left, right, alpha=.12, color="#0891B2")
                label = decode_axis.annotate(event.label, ((left + right) / 2, .3 + .35 * (index % 2)),
                                             ha="center", fontsize=8, picker=True, annotation_clip=True)
                self._decode_artists[label] = event
                if event is self._selected_decode:
                    for axis in axes:
                        axis.axvline(left, color="#0891B2", linestyle="--")
                        if right > left:
                            axis.axvspan(left, right, color="#0891B2", alpha=.14)
            if self.i2c_analysis.decode_reason:
                decode_axis.text(.01, .5, self.i2c_analysis.decode_reason, transform=decode_axis.transAxes)
        else:
            by_signal = {self._signal(source): source for source in cleaners}
            if self.protocol in {"SPI", "QSPI"} and "CS" in by_signal:
                edges = cleaners[by_signal["CS"]].edges()
                start = next((edge.time for edge in edges if edge.direction == "fall"), None)
                if start is not None:
                    stop = next((edge.time for edge in edges if edge.direction == "rise" and edge.time > start), None)
                    for timestamp, color in ((start, "#008000"), (stop, "#DC2626")):
                        if timestamp is not None:
                            for axis in (*axes, decode_axis):
                                axis.axvline(timestamp * 1e9, color=color, linestyle="--", linewidth=1)
            elif self.protocol == "I3C" and {"SCL", "SDA"} <= by_signal.keys():
                for event in I2CDecoder(cleaners[by_signal["SCL"]], cleaners[by_signal["SDA"]]).decode_events():
                    decode_axis.text(event.start * 1e9, .5, event.label, fontsize=8)
        decode_axis.set(ylim=(0, 1), yticks=[], ylabel="Decode")
        decode_axis.tick_params(axis="x", bottom=False, labelbottom=False)

    def _select_decode_event(self, picked) -> None:
        event = self._decode_artists.get(picked.artist)
        if event is None:
            return
        self._selected_decode = event
        self._selected_measurement = None
        self._set_table_selection_visual(None)
        left, right = event.start * 1e9, event.end * 1e9
        full_span = self._full_xlim[1] - self._full_xlim[0] if self._full_xlim else 1
        padding = max((right - left) * .2, full_span * .015, 1)
        self._zoom_xlim = (left - padding, right + padding)
        self.refresh(rebuild_results=False)
