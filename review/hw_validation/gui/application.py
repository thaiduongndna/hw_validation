from ..core.dependencies import *
from ..core.models import *
from ..analysis.i2c_uncertainty import TEK_DTA_MODELS, TimingUncertainty
from ..instruments.tek_mso64 import I2CReplaySource, LocalWaveformSource, TekMSO64
from ..run.protocols import *
from .protocol_selector import ProtocolTabSwitcher
from .waveform_viewer import WaveformViewer
from .dialogs import BMCSshConsole, CustomSpecDialog, ScriptRunner

class HardwareValidationApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Hardware Validation Tool")
        native_scaling = float(self.tk.call("tk", "scaling"))
        # Preserve the compact laptop layout, while scaling controls and plot
        # text for ultrawide monitors where fixed 7–10 pt labels are too small.
        laptop_scaling = max(1.0, min(native_scaling, self.winfo_screenheight() / 900.0))
        self._laptop_scaling = laptop_scaling
        screen_ratio = self.winfo_screenwidth() / max(1, self.winfo_screenheight())
        # Windows/Tk can expose a logical rather than physical pixel width
        # after moving between monitors.  The physical width is a reliable
        # fallback for a 34-inch ultrawide display.
        physical_width_mm = self.winfo_screenmmwidth()
        self.is_large_display = screen_ratio >= 2.05 or physical_width_mm >= 650
        self.ui_scale = (2.00 if self.is_large_display
                         else min(1.40, max(1.0, self.winfo_screenwidth() / 1920.0)))
        # Tk controls keep the laptop-sized point scale on every monitor.
        # The waveform canvas has its own larger ultrawide text scale below.
        self.viewer_scale = 3.00 if self.is_large_display else 1.00
        display_scaling = laptop_scaling
        self._display_scaling = display_scaling
        self.tk.call("tk", "scaling", display_scaling)
        self.geometry("1280x780")
        self.after_idle(lambda: self.state("zoomed"))
        self.minsize(1100, 580)
        self.configure(bg="#F7F8FC")
        self.scope: TekMSO64 | LocalWaveformSource | None = None
        self.bmc_console: BMCSshConsole | None = None
        self.script_runner: ScriptRunner | None = None
        self.source_mode_var = tk.StringVar(value="visa")
        self._last_source_mode = "visa"
        self._source_value_cache: dict[str, dict[str, str]] = {"visa": {}, "local": {}}
        self._source_browse_buttons: dict[str, ttk.Button] = {}
        self._source_mode_buttons: dict[str, tk.Radiobutton] = {}
        self.export_folder_var = tk.StringVar(value=str(Path.cwd() / "local_waveform_export"))
        self._visa_export_button: ttk.Button | None = None
        self._visa_export_browse_button: ttk.Button | None = None
        self._export_in_progress = False
        self._connect_in_progress = False
        self.i2c_profile: I2CProfile | None = None
        self.i2c_timing_mode = tk.StringVar(value="Auto")
        self._i2c_timing_overrides: dict[str, TimingUncertainty] = {}
        self.i2c_save_manifest = tk.BooleanVar(value=False)
        self._i2c_cancel: threading.Event | None = None
        self._i2c_command_ready = threading.Event()
        self._i2c_waiting_for_command = False
        self._i2c_transcript: list[dict[str, str]] = []
        self._i2c_runner: MeasurementRunner | None = None
        self._i2c_viewer_mapping: dict[str, str] | None = None
        self._other_runs = 0
        self._netlist_selection_file: Path | None = None
        self._netlist_scope_command_file: Path | None = None
        self._netlist_selection_polling = False
        self.netlist_extractor_process: subprocess.Popen | None = None
        self._script_i2c_bus: str | None = None
        self._script_i2c_address: str | None = None
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.custom_specs: dict[str, dict[str, tuple[str, float]]] = {"Master": {}, "Slave": {}}
        self.i3c_custom_specs: dict[str, dict[str, tuple[str, float]]] = {"Controller": {}, "Target": {}}
        self.spi_custom_specs: dict[str, dict[str, tuple[str, float]]] = {"Write": {}, "Read": {}}
        self.qspi_custom_specs: dict[str, dict[str, tuple[str, float]]] = {"Write": {}, "Read": {}}
        self.jtag_custom_specs: dict[str, dict[str, tuple[str, float]]] = {"Write": {}, "Read": {}}
        self.uart_custom_specs: dict[str, dict[str, tuple[str, float]]] = {"TX": {}, "RX": {}}
        self.vga_custom_specs: dict[str, dict[str, tuple[str, float]]] = {"RGB": {}, "Sync": {}}
        self.sgpio_custom_specs: dict[str, dict[str, tuple[str, float]]] = {"Master": {}, "Slave": {}}
        self.pesti_custom_specs: dict[str, dict[str, tuple[str, float]]] = {"Initiator": {}, "Target": {}}
        self.viewer_data: dict[str, tuple[dict[str, Waveform], dict[str, dict[str, Metric]]]] = {}
        self._configure_style()
        self._build_ui()
        self.after(100, self._drain_events)
        self.after(250, self._adapt_display_scale)
        self._display_adapt_job: str | None = None
        self.bind("<Configure>", self._queue_display_adaptation, add="+")

    def _queue_display_adaptation(self, event: tk.Event) -> None:
        """Re-evaluate scale after moving a maximized window between screens."""
        if event.widget is not self:
            return
        if self._display_adapt_job is not None:
            self.after_cancel(self._display_adapt_job)
        self._display_adapt_job = self.after(300, self._adapt_display_scale)

    def _adapt_display_scale(self) -> None:
        """Apply ultrawide scaling after Windows has maximized the window."""
        self._display_adapt_job = None
        width, height = self.winfo_width(), self.winfo_height()
        if width < 100 or height < 100:
            self.after(250, self._adapt_display_scale)
            return
        # 34-inch desktop monitors reliably provide a maximized window of at
        # least 2000 logical pixels. This avoids relying only on DPI metadata,
        # which is often inherited from the laptop display on Windows.
        is_ultrawide = (width >= 2000 or width / height >= 2.05
                        or self.winfo_screenmmwidth() >= 650)
        target = (2.00 if is_ultrawide else
                  max(self._laptop_scaling, min(1.40, max(1.0, width / 1920.0))))
        if is_ultrawide != self.is_large_display or abs(target - self.ui_scale) > .01:
            self.is_large_display = is_ultrawide
            self.ui_scale = target
            self.viewer_scale = 3.00 if is_ultrawide else 1.00
            self._display_scaling = self._laptop_scaling
            self.tk.call("tk", "scaling", self._display_scaling)
            self._configure_style()
            if self.embedded_viewer is not None:
                self.embedded_viewer._plot_scale = self.viewer_scale
                self.after_idle(self.embedded_viewer.refresh)

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        # Keep the compact laptop layout at its original size.  The 2× scale
        # is reserved exclusively for the detected ultrawide display.
        # Controls need only a modest boost on the 34-inch display; reserve
        # the stronger 3× scaling for the waveform canvas itself.
        font_size = (lambda base: round(base * 1.15)
                     if self.is_large_display else base)
        # ttk explicit fonts do not reliably follow ``tk scaling`` after a
        # window moves to another monitor.  Size them here from the display
        # scale so labels stay legible on an ultrawide screen.
        # "Glass" palette: keep enough contrast for engineering work while
        # replacing the old flat grey panels with softly layered surfaces.
        app_background = "#EEF2F8"
        glass_surface = "#F9FBFF"
        glass_border = "#D6E0F0"
        ink = "#172033"
        muted_ink = "#64748B"
        accent = "#5B5CE2"
        accent_dark = "#4546C5"
        accent_soft = "#E7E9FF"
        style.configure(".", font=("Segoe UI", font_size(10)), background=app_background, foreground=ink)
        style.configure("App.TFrame", background=app_background)
        style.configure("Card.TFrame", background=glass_surface, relief="solid", borderwidth=1,
                        bordercolor=glass_border, lightcolor="#FFFFFF", darkcolor=glass_border)
        style.configure("ViewerPanel.TFrame", background=glass_surface, relief="solid", borderwidth=1,
                        bordercolor=glass_border, lightcolor="#FFFFFF", darkcolor=glass_border)
        style.configure("ProtocolBar.TFrame", background=glass_surface, relief="solid", borderwidth=1,
                        bordercolor=glass_border, lightcolor="#FFFFFF", darkcolor=glass_border)
        style.configure("ProtocolSelect.TLabel", background=glass_surface, foreground=muted_ink,
                        font=("Segoe UI", font_size(11), "bold"))
        style.configure("Protocol.TMenubutton", foreground="#3730A3", background=accent_soft,
                        arrowcolor=accent, bordercolor="#C7CEFF",
                        lightcolor="#FFFFFF", darkcolor="#C7CEFF", padding=(16, 8),
                        font=("Segoe UI", font_size(12), "bold"))
        style.map("Protocol.TMenubutton", foreground=[("active", "#312E81")],
                  background=[("active", "#DDE2FF"), ("pressed", "#C7CEFF")],
                  bordercolor=[("active", "#929CFA"), ("focus", "#7C86F4")])
        style.configure("Protocol.TNotebook", background=app_background, borderwidth=0,
                        tabmargins=(2, 4, 2, 0))
        style.configure("Protocol.TNotebook.Tab", background="#F1F5F9", foreground="#475569",
                        padding=(26, 9), font=("Segoe UI", font_size(10), "bold"), borderwidth=0,
                        relief="flat")
        style.map("Protocol.TNotebook.Tab",
                  background=[("selected", "#4F46E5"), ("active", "#EDE9FE")],
                  foreground=[("selected", "#FFFFFF"), ("active", "#172554")])
        # Use a flat header rather than a large blue framed banner: it leaves
        # the fixed protocol panel visually quiet and gives the viewer room.
        style.configure("Header.TFrame", background=glass_surface)
        style.configure("Header.TLabel", background=glass_surface, foreground="#0F172A",
                        font=("Segoe UI", font_size(16), "bold"))
        style.configure("HeaderSub.TLabel", background=glass_surface, foreground=muted_ink,
                        font=("Segoe UI", font_size(9)))
        style.configure("Section.TLabel", background=app_background, foreground="#334155",
                        font=("Segoe UI", font_size(10), "bold"))
        style.configure("ViewerTitle.TLabel", background=glass_surface, foreground="#1E293B",
                        font=("Segoe UI", font_size(11), "bold"))
        style.configure("ViewerHint.TLabel", background=glass_surface, foreground=muted_ink,
                        font=("Segoe UI", font_size(9)))
        style.configure("Status.TLabel", background="#E8EEFF", foreground="#3730A3",
                        padding=(12, 8), font=("Segoe UI", font_size(9)), relief="solid", borderwidth=1,
                        bordercolor="#C9D5FF")
        style.configure("Primary.TButton", background=accent, foreground="#FFFFFF",
                        padding=(15, 9), font=("Segoe UI", font_size(9), "bold"), borderwidth=0,
                        focuscolor="#BFC6FF")
        style.map("Primary.TButton", background=[("active", accent_dark), ("pressed", "#3730A3"), ("disabled", "#A5B4FC")])
        style.configure("Secondary.TButton", background="#F4F7FC", foreground="#334155",
                        padding=(12, 7), font=("Segoe UI", font_size(9), "bold"), borderwidth=1,
                        bordercolor="#D5DFEE", lightcolor="#FFFFFF", darkcolor="#D5DFEE",
                        focuscolor="#BFC6FF")
        style.map("Secondary.TButton", background=[("active", "#E8EDFA"), ("pressed", "#DCE4F5")],
                  foreground=[("active", "#0F172A")], bordercolor=[("active", "#AEBBDA")])
        style.configure("Toolbar.TButton", background="#F4F7FC", foreground="#334155",
                        padding=(11, 7), font=("Segoe UI", font_size(9), "bold"), borderwidth=1,
                        bordercolor="#D5DFEE", focuscolor="#BFC6FF")
        style.map("Toolbar.TButton", background=[("active", "#E8EDFA"), ("pressed", "#DCE4F5")],
                  foreground=[("active", "#0F172A")], bordercolor=[("active", "#AEBBDA")])
        style.configure("Use.TCheckbutton", background="#F4F7FC", foreground="#475569",
                        padding=(9, 5), font=("Segoe UI", font_size(8), "bold"), borderwidth=0,
                        focuscolor="#C4B5FD")
        style.map("Use.TCheckbutton",
                  background=[("selected", accent), ("active", "#E7E9FF")],
                  foreground=[("selected", "#FFFFFF"), ("active", "#312E81")])
        style.configure("TEntry", padding=(8, 6), font=("Segoe UI", font_size(10)),
                        fieldbackground="#FCFDFF", foreground="#1E293B", bordercolor="#CCD8E8",
                        lightcolor="#FFFFFF", darkcolor="#CCD8E8")
        style.map("TEntry", bordercolor=[("focus", "#7C86F4")], lightcolor=[("focus", "#C7CEFF")])
        # A blank readonly Combobox otherwise inherits pure white on Windows
        # and looks as if its control disappeared.  Keep it a subtly tinted
        # bubble until the operator chooses a value.
        style.configure("TCombobox", padding=(8, 5), font=("Segoe UI", font_size(10)),
                        fieldbackground="#F8FAFC", foreground="#1E293B", bordercolor="#CCD8E8",
                        arrowcolor=accent, selectforeground="#1E293B",
                        selectbackground=accent_soft)
        style.map("TCombobox", bordercolor=[("focus", "#7C86F4"), ("readonly", "#CCD8E8")],
                  fieldbackground=[("readonly", "#F8FAFC"), ("focus", "#FFFFFF")],
                  # Windows can retain the popup selection's white text when
                  # a readonly ComboBox regains focus.  Specify every normal
                  # interactive state so its value always remains readable.
                  foreground=[("focus", "#1E293B"), ("readonly", "#1E293B"),
                              ("!disabled", "#1E293B")],
                  selectforeground=[("focus", "#1E293B"), ("readonly", "#1E293B"),
                                  ("!disabled", "#1E293B")])
        style.configure("TScrollbar", background="#BBC8DC", troughcolor="#EAF0F8", bordercolor="#EAF0F8",
                        arrowcolor="#64748B")

    def _build_ui(self) -> None:
        # A single scrollable surface keeps the fixed bottom waveform panel
        # reachable even when a full capture requires more vertical space than
        # the monitor can display at once.
        # Keep protocol status outside the scrollable configuration area.  A
        # page can grow or be clipped on a short screen, but its current state
        # must remain visible and must never be overpainted by the waveform
        # panel below.
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0, minsize=390)
        self.rowconfigure(1, weight=0, minsize=48)
        self.rowconfigure(2, weight=1, minsize=250)
        self.protocol_host = ttk.Frame(self, style="App.TFrame", height=420)
        self.protocol_host.grid(row=0, column=0, sticky="nsew")
        self.protocol_host.grid_propagate(False)
        self.protocol_host.columnconfigure(0, weight=1); self.protocol_host.rowconfigure(0, weight=1)
        self._protocol_canvas = tk.Canvas(self.protocol_host, background="#EEF2F8", highlightthickness=0, borderwidth=0)
        self._protocol_canvas.grid(row=0, column=0, sticky="nsew")
        protocol_shell = ttk.Frame(self._protocol_canvas, padding=10, style="App.TFrame")
        self._protocol_shell_window = self._protocol_canvas.create_window((0, 0), window=protocol_shell, anchor="nw")
        protocol_shell.bind("<Configure>", self._update_protocol_scrollregion)
        self._protocol_canvas.bind("<Configure>", self._resize_protocol_shell)
        protocol_shell.columnconfigure(0, weight=1)
        notebook = ProtocolTabSwitcher(protocol_shell)
        notebook.grid(row=0, column=0, sticky="ew")
        self.protocol_status_host = ttk.Frame(self, padding=(14, 3), style="App.TFrame")
        self.protocol_status_host.grid(row=1, column=0, sticky="ew")
        self.protocol_status_host.columnconfigure(0, weight=1)
        self.viewer_host = ttk.Frame(self, padding=(14, 10, 14, 12), style="ViewerPanel.TFrame")
        self.viewer_host.grid(row=2, column=0, sticky="nsew")
        viewer_header = ttk.Frame(self.viewer_host, style="ViewerPanel.TFrame")
        viewer_header.pack(fill="x", padx=10, pady=(8, 4))
        ttk.Label(viewer_header, text="Waveform Viewer", style="ViewerTitle.TLabel").pack(side="left")
        ttk.Label(viewer_header, text="Live analysis workspace", style="ViewerHint.TLabel").pack(side="right")
        ttk.Label(self.viewer_host, text="Connect to the source, then press Load waveform.", style="Status.TLabel").pack(fill="x", padx=10, pady=(0, 10))
        self.embedded_viewer: WaveformViewer | None = None
        root = ttk.Frame(notebook.pages, padding=14, style="App.TFrame")
        notebook.add(root, text="I²C")
        self.protocol_tabs = notebook
        self.root_frame = root
        root.columnconfigure(1, weight=1)
        root.columnconfigure(5, weight=1)
        header = ttk.Frame(root, padding=(14, 12), style="Header.TFrame")
        header.grid(row=0, column=0, columnspan=6, sticky="ew", pady=(0, 14))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="I²C Electrical Timing", style="Header.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="Tektronix MSO64 • waveform capture, protocol decode and UM10204 report",
                  style="HeaderSub.TLabel").grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.address_var = tk.StringVar(value="10.39.64.100")
        self.output_var = tk.StringVar(value=str(Path.cwd() / "i2c_results"))
        self.address_label = ttk.Label(root, text="Scope IP address:")
        self.address_label.grid(row=1, column=0, sticky="w")
        ttk.Entry(root, textvariable=self.address_var, width=42).grid(row=1, column=1, sticky="ew")
        self.connect_button = ttk.Button(root, text="Connect", command=self.connect_scope, style="Secondary.TButton")
        self.connect_button.grid(row=1, column=2, padx=(8, 0))
        ttk.Label(root, text="Board output folder:").grid(row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(root, textvariable=self.output_var).grid(row=2, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(root, text="Browse…", command=self.choose_output, style="Secondary.TButton").grid(row=2, column=3, padx=(8, 0), pady=(10, 0))
        ttk.Button(root, text="Custom specs…", command=self.edit_custom_specs, style="Secondary.TButton").grid(row=2, column=4, padx=(8, 0), pady=(10, 0))
        ttk.Button(root, text="Waveform viewer…", command=lambda: self.open_waveform_viewer("I2C"), style="Secondary.TButton").grid(row=2, column=5, padx=(8, 0), pady=(10, 0))
        ttk.Label(root, text="Probe map", style="Section.TLabel").grid(row=3, column=0, sticky="w", pady=(20, 2))
        ttk.Label(root, text="Declare the physical observation for every enabled channel.").grid(row=3, column=1, columnspan=4, sticky="e", pady=(20, 2))
        labels = ("Include", "Report signal name", "Scope", "Line", "Driver", "Probe location")
        for col, label in enumerate(labels):
            ttk.Label(root, text=label, style="Section.TLabel").grid(row=4, column=col, sticky="w", padx=3)
        self.channel_rows: list[dict[str, object]] = []
        defaults = [("Master_SCL", "CH1", "SCL", "Master"), ("Master_SDA", "CH2", "SDA", "Master"),
                    ("Slave_SCL", "CH3", "SCL", "Slave"), ("Slave_SDA", "CH4", "SDA", "Slave")]
        for row, (label, source, line, driver) in enumerate(defaults, start=5):
            self.channel_rows.append(self._channel_row(root, row, label, source, line, driver))
        self.run_button = ttk.Button(root, text="Measure captured frame", command=self.run_measurement,
                                     state="disabled", style="Primary.TButton")
        self.run_button.grid(row=9, column=0, pady=(20, 0), sticky="w")
        self.i2c_stop_button = ttk.Button(root, text="Stop", command=self.stop_i2c_run, state="disabled")
        self.i2c_stop_button.grid(row=9, column=1, pady=(20, 0), sticky="w")
        self.i2c_profile_button = ttk.Button(root, text="Load I2C profile…", command=self.load_i2c_profile)
        self.i2c_profile_button.grid(row=9, column=2, pady=(20, 0), sticky="w")
        self.i2c_retry_button = ttk.Button(root, text="Export saved run…", command=self.export_i2c_run, state="disabled")
        self.i2c_retry_button.grid(row=9, column=3, pady=(20, 0), sticky="w")
        ttk.Button(root, text="Open I2C replay…", command=self.open_i2c_replay).grid(
            row=9, column=4, pady=(20, 0), sticky="w")
        ttk.Checkbutton(root, text="Save JSON manifest", variable=self.i2c_save_manifest).grid(
            row=9, column=5, pady=(20, 0), sticky="w")
        timing_controls = ttk.Frame(root)
        timing_controls.grid(row=2, column=5, sticky="e", padx=(8, 0), pady=(10, 0))
        ttk.Label(timing_controls, text="Timing uncertainty").pack(side="left", padx=(0, 6))
        self.i2c_timing_selector = ttk.Combobox(timing_controls, values=("Auto", "Manual"), width=9,
                                               state="readonly", textvariable=self.i2c_timing_mode)
        self.i2c_timing_selector.pack(side="left")
        self.i2c_timing_button = ttk.Button(timing_controls, text="Timing settings…", command=self.edit_i2c_timing)
        self.i2c_timing_button.pack(side="left", padx=(6, 0))
        self.status_var = tk.StringVar(value="Confirm the mapping, connect to the scope, and arm for a new I2C capture.")
        ttk.Label(root, textvariable=self.status_var, style="Status.TLabel", wraplength=1000).grid(row=10, column=0, columnspan=6, sticky="ew", pady=(12, 0))
        self._build_i3c_tab(notebook)
        self._build_spi_tab(notebook)
        self._build_qspi_tab(notebook)
        self._build_jtag_tab(notebook)
        self._build_uart_tab(notebook)
        self._build_vga_tab(notebook)
        self._build_sgpio_tab(notebook)
        self._build_pesti_tab(notebook)
        notebook.on_select = self._protocol_changed
        self._remove_waveform_viewer_buttons()
        self._remove_protocol_headers()
        self._build_pinned_protocol_status()
        self._remove_protocol_status_labels()
        # Tool actions are grouped in a single compact chip.  Native controls
        # remain accessible to the keyboard while the low-contrast surface
        # visually separates utility actions from protocol selection.
        action_group = tk.Frame(notebook.bar, bg="#F4F7FC", highlightbackground="#D5DFEE",
                                highlightthickness=1, bd=0, padx=5, pady=5)
        action_group.pack(side="right", padx=(0, 8), pady=3)
        ttk.Button(action_group, text="Netlist extractor", command=self.open_netlist_extractor,
                   style="Toolbar.TButton").pack(side="left", padx=(0, 4))
        ttk.Button(action_group, text="Script", command=self.open_script_runner,
                   style="Toolbar.TButton").pack(side="left", padx=(0, 4))
        ttk.Button(action_group, text="Console", command=self.open_bmc_console,
                   style="Toolbar.TButton").pack(side="left")
        self._build_source_selector(notebook.bar)

    def open_bmc_console(self) -> None:
        """Open one reusable terminal window for the BMC SSH session."""
        console = self.bmc_console
        if console is not None:
            try:
                if console.winfo_exists():
                    console.deiconify()
                    console.lift()
                    console.focus_force()
                    return
            except tk.TclError:
                pass
        self.bmc_console = BMCSshConsole(self, before_send=self._before_board_command,
                                         after_send=self._after_board_command,
                                         on_output=self._record_board_output)

    def open_netlist_extractor(self) -> None:
        """Open the bundled, standalone Cadence Netlist Extractor GUI."""
        existing = self.netlist_extractor_process
        if existing is not None and existing.poll() is None:
            self.status_var.set("Netlist Extractor is already open.")
            return
        active_scope = self.scope if isinstance(self.scope, TekMSO64) else None
        launcher = PROJECT_ROOT / "tools" / "netlist_extractor" / "launch_netlist_extractor.py"
        if not launcher.is_file():
            messagebox.showerror("Netlist Extractor unavailable",
                                 f"The bundled launcher is missing:\n{launcher}")
            return
        # Use the interpreter that already owns the Main GUI.  This keeps the
        # Netlist Extractor on the same installed dependency set and removes
        # the former hard dependency on PROJECT_ROOT/v.
        runtime_python = Path(sys.executable).resolve()
        if not runtime_python.is_file():
            messagebox.showerror(
                "Netlist Extractor runtime unavailable",
                "The Python interpreter running the Main GUI is unavailable:\n\n"
                f"{runtime_python}",
            )
            return
        try:
            environment = os.environ.copy()
            if active_scope is not None and active_scope.scope is not None:
                environment["HWVT_SCOPE_RESOURCE"] = active_scope.resource_name
            # Netlist Extractor is a separate process.  Give this launch a
            # private, atomic JSON hand-off file so an endpoint double-click
            # can update this existing main-window mapping without exposing a
            # network listener on the workstation.
            selection_file = Path(tempfile.gettempdir()) / f"hwvt-netlist-selection-{uuid.uuid4().hex}.json"
            try:
                selection_file.unlink(missing_ok=True)
            except OSError:
                pass
            self._netlist_selection_file = selection_file
            environment["HWVT_NETLIST_SELECTION_FILE"] = str(selection_file)
            scope_command_file = Path(tempfile.gettempdir()) / f"hwvt-netlist-scope-command-{uuid.uuid4().hex}.json"
            scope_response_file = scope_command_file.with_name(scope_command_file.stem + "-response.json")
            for handoff_file in (scope_command_file, scope_response_file):
                try:
                    handoff_file.unlink(missing_ok=True)
                except OSError:
                    pass
            self._netlist_scope_command_file = scope_command_file
            environment["HWVT_NETLIST_SCOPE_COMMAND_FILE"] = str(scope_command_file)
            environment["HWVT_NETLIST_SCOPE_RESPONSE_FILE"] = str(scope_response_file)
            environment["HWVT_MAIN_SCOPE_CONNECTED"] = "1" if active_scope is not None and active_scope.scope is not None else "0"
            if not self._netlist_selection_polling:
                self._netlist_selection_polling = True
                self.after(200, self._poll_netlist_selection)
            self.netlist_extractor_process = subprocess.Popen(
                [str(runtime_python), str(launcher)], cwd=str(launcher.parent),
                env=environment,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as error:
            messagebox.showerror("Cannot open Netlist Extractor", str(error))

    def _stop_netlist_extractor(self) -> None:
        """Ensure the separately launched PySide window cannot outlive Tk."""
        process, self.netlist_extractor_process = self.netlist_extractor_process, None
        if process is None or process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                LOG.warning("Could not stop Netlist Extractor process %s", process.pid)
        except OSError:
            LOG.warning("Could not terminate Netlist Extractor process %s", process.pid, exc_info=True)

    def _poll_netlist_selection(self) -> None:
        """Consume an endpoint selection sent by the bundled extractor."""
        try:
            selection_file = self._netlist_selection_file
            if selection_file is not None and selection_file.is_file():
                try:
                    payload = json.loads(selection_file.read_text(encoding="utf-8"))
                    selection_file.unlink(missing_ok=True)
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                    LOG.warning("Cannot read Netlist Extractor selection: %s", error)
                else:
                    if isinstance(payload, dict):
                        self._apply_netlist_i2c_selection(payload)
            self._poll_netlist_scope_command()
        finally:
            if self.winfo_exists():
                self.after(200, self._poll_netlist_selection)

    def _poll_netlist_scope_command(self) -> None:
        """Execute one private scope command from the PySide Netlist Extractor.

        VISA handles cannot be shared between two Windows processes.  The
        extractor therefore asks this Tk process to operate its already-open
        handle; the response file is private to this one launch.
        """
        command_file = self._netlist_scope_command_file
        if command_file is None or not command_file.is_file():
            return
        try:
            payload = json.loads(command_file.read_text(encoding="utf-8"))
            command_file.unlink(missing_ok=True)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            LOG.warning("Cannot read Netlist Extractor scope command: %s", error)
            return
        if not isinstance(payload, dict):
            return
        response_file_text = str(payload.get("response_file", "")).strip()
        response: dict[str, object] = {"id": payload.get("id"), "ok": False}
        try:
            action = str(payload.get("action", "")).strip()
            if action == "arm_single":
                response["message"] = self.arm_scope_single_for_script()
            elif action == "begin_config":
                self.begin_i2c_scope_config()
                response["message"] = "Scope configuration session started."
            elif action == "configure_after_script":
                response["message"] = self.configure_i2c_scope_after_script()
                response["needs_recapture"] = self.i2c_scope_needs_recapture()
            elif action == "needs_recapture":
                response["needs_recapture"] = self.i2c_scope_needs_recapture()
            else:
                raise RuntimeError(f"Unsupported Netlist Extractor scope command: {action}")
            response["ok"] = True
        except Exception as error:
            LOG.warning("Netlist Extractor scope command failed", exc_info=True)
            response["error"] = str(error)
        if not response_file_text:
            return
        response_file = Path(response_file_text)
        temporary = response_file.with_suffix(response_file.suffix + ".tmp")
        try:
            temporary.write_text(json.dumps(response), encoding="utf-8")
            os.replace(temporary, response_file)
        except OSError as error:
            LOG.warning("Cannot reply to Netlist Extractor scope command: %s", error)

    def _apply_netlist_i2c_selection(self, payload: dict[str, object]) -> None:
        """Update I²C report/scope labels from the selected addressed endpoint."""
        if payload.get("kind") != "i2c_endpoint":
            return
        raw_names = payload.get("signal_names")
        raw_locations = payload.get("probe_locations")
        if not isinstance(raw_names, dict):
            return
        signal_names = {
            str(role): str(name).strip()
            for role, name in raw_names.items()
            if str(name).strip()
        }
        probe_locations = {
            str(role): str(location).strip()
            for role, location in raw_locations.items()
            if str(location).strip()
        } if isinstance(raw_locations, dict) else {}
        if not signal_names:
            return

        # Persist the addressed endpoint for Script Runner.  The same payload
        # is also used to update visible report labels, so there is one source
        # of truth for netlist, BMC traffic and scope probes.
        raw_bus = str(payload.get("i2c_bus", "")).strip()
        raw_address = str(payload.get("i2c_address", payload.get("address", ""))).strip()
        if raw_bus:
            self._script_i2c_bus = raw_bus
        if raw_address:
            self._script_i2c_address = raw_address

        scope_labels: dict[str, str] = {}
        updated: list[str] = []
        for row in self.channel_rows:
            driver = str(row["driver"].get()).strip().title()
            line = str(row["line"].get()).strip().upper()
            role = f"{driver}_{line}"
            name = signal_names.get(role)
            if not name:
                continue
            row["name"].set(name)
            location = probe_locations.get(role)
            if location:
                row["location"].set(location)
            source = str(row["scope"].get()).strip().upper()
            if source in {"CH1", "CH2", "CH3", "CH4"}:
                scope_labels[source] = name
            updated.append(f"{role} → {name}")

        if not updated:
            return
        refdes = str(payload.get("refdes", "endpoint")).strip() or "endpoint"
        try:
            if isinstance(self.scope, TekMSO64) and self.scope.scope is not None:
                self.scope.set_channel_labels(scope_labels)
                scope_status = " Scope channel labels updated."
            else:
                scope_status = " Scope is not connected; only report signal names were updated."
        except Exception as error:
            LOG.warning("Could not set scope labels from Netlist Extractor", exc_info=True)
            scope_status = f" Report names updated, but scope labels were not changed: {error}"
        self.status_var.set(f"Netlist endpoint {refdes}: " + "; ".join(updated) + scope_status)

    def open_script_runner(self) -> None:
        """Open the shared Bash-script runner without changing protocol UI."""
        runner = self.script_runner
        if runner is not None:
            try:
                if runner.winfo_exists():
                    runner.deiconify()
                    runner.lift()
                    runner.focus_force()
                    runner.refresh_scope_state()
                    return
            except tk.TclError:
                pass
        self.script_runner = ScriptRunner(
            self, DEFAULT_SCRIPT_PATH,
            configure_scope=self.configure_i2c_scope_after_script,
            trigger_scope=self.arm_scope_single_for_script,
            scope_needs_recapture=self.i2c_scope_needs_recapture,
            script_environment=self.script_environment,
            scope_is_connected=self.is_visa_scope_connected,
            prepare_scope_retry=self.advance_i2c_scope_config_trial,
            begin_scope_config=self.begin_i2c_scope_config,
        )

    def is_visa_scope_connected(self) -> bool:
        """Return true only for the existing VISA session in this GUI."""
        return (self.source_mode_var.get() == "visa"
                and isinstance(self.scope, TekMSO64)
                and self.scope.scope is not None)

    def _refresh_script_runner_scope_state(self) -> None:
        """Reflect Connect/Disconnect immediately in an open Script Runner."""
        runner = self.script_runner
        if runner is None:
            return
        try:
            if runner.winfo_exists():
                runner.refresh_scope_state()
        except tk.TclError:
            pass

    def script_environment(self) -> dict[str, str]:
        """Return BMC/I²C settings for a child traffic script.

        Prefer an addressed Netlist Extractor selection.  Scope labels are
        intentionally never used as a Linux-adapter number: a board net such
        as I2C6 can be exposed as adapter 0x9 by the BMC kernel.
        """
        values: dict[str, str] = {}
        console = self.bmc_console
        if console is not None:
            try:
                if console.winfo_exists():
                    if console.host_var.get().strip():
                        values["HWVT_BMC_HOST"] = console.host_var.get().strip()
                    if console.user_var.get().strip():
                        values["HWVT_BMC_USERNAME"] = console.user_var.get().strip()
                    # An intentionally blank password is valid; do not
                    # overwrite bmc_i2cget.py's direct-launch default unless
                    # the user supplied one in Console.
                    if console.password_var.get():
                        values["HWVT_BMC_PASSWORD"] = console.password_var.get()
            except tk.TclError:
                pass
        bus = self._script_i2c_bus
        if bus:
            values["HWVT_I2C_BUS"] = bus
        if self._script_i2c_address:
            values["HWVT_I2C_ADDRESS"] = self._script_i2c_address
        return values

    def arm_scope_single_for_script(self) -> str:
        """Arm the active VISA scope (or the configured I²C scope) once."""
        active_scope = self.scope if isinstance(self.scope, TekMSO64) else None
        if active_scope is None or not self.is_visa_scope_connected():
            raise RuntimeError("Connect the oscilloscope in VISA mode from the main GUI before using Trigger scope.")
        if self._i2c_cancel is not None or self._export_in_progress or self._other_runs:
            raise RuntimeError("The scope is busy with another measurement or export.")
        if self.embedded_viewer is not None and self.embedded_viewer._load_in_progress:
            raise RuntimeError("Wait until the waveform viewer finishes loading.")
        active_scope.capture_settings.clear()
        message = active_scope.arm_single_trigger()
        self.events.put(("i2c_script_armed", active_scope))
        return message

    def configure_i2c_scope_after_script(self) -> str:
        """Apply the approved 100 kHz I²C display rule to the latest capture."""
        active_scope = self.scope if isinstance(self.scope, TekMSO64) else None
        if active_scope is None or not self.is_visa_scope_connected():
            raise RuntimeError("Connect the oscilloscope in VISA mode from the main GUI before Config scope.")
        return active_scope.configure_i2c_100khz_display()

    def begin_i2c_scope_config(self) -> None:
        """Start one new Config Scope transaction from the latest capture."""
        active_scope = self.scope if isinstance(self.scope, TekMSO64) else None
        if active_scope is None or not self.is_visa_scope_connected():
            raise RuntimeError("Connect the oscilloscope in VISA mode from the main GUI before Config scope.")
        active_scope.begin_i2c_config_session()

    def advance_i2c_scope_config_trial(self) -> str:
        """Change only display scales between failed Config-scope captures."""
        active_scope = self.scope if isinstance(self.scope, TekMSO64) else None
        if active_scope is None or not self.is_visa_scope_connected():
            raise RuntimeError("Connect the oscilloscope in VISA mode from the main GUI before Config scope.")
        return active_scope.advance_i2c_config_trial()

    def i2c_scope_needs_recapture(self) -> bool:
        """Tell Script Runner whether its latest fit changed time/div."""
        return bool(isinstance(self.scope, TekMSO64) and self.scope.i2c_display_needs_recapture)

    def _source_pages(self) -> tuple[tuple[str, tk.StringVar, ttk.Label, ttk.Button], ...]:
        """Return every protocol page's common acquisition controls."""
        return (
            ("I2C", self.address_var, self.address_label, self.connect_button),
            ("I3C", self.i3c_address_var, self.i3c_address_label, self.i3c_connect_button),
            ("SPI", self.spi_address_var, self.spi_address_label, self.spi_connect_button),
            ("QSPI", self.qspi_address_var, self.qspi_address_label, self.qspi_connect_button),
            ("JTAG", self.jtag_address_var, self.jtag_address_label, self.jtag_connect_button),
            ("UART", self.uart_address_var, self.uart_address_label, self.uart_connect_button),
            ("VGA", self.vga_address_var, self.vga_address_label, self.vga_connect_button),
            ("SGPIO", self.sgpio_address_var, self.sgpio_address_label, self.sgpio_connect_button),
            ("PESTI", self.pesti_address_var, self.pesti_address_label, self.pesti_connect_button),
        )

    def _build_source_selector(self, parent: tk.Misc) -> None:
        """Add one shared source selector for VISA and saved-waveform modes."""
        # A compact raised-looking acquisition chip: native Tk child widgets
        # cannot be transparent, so use the white protocol card underneath.
        source_bar = tk.Frame(parent, bg="#F4F7FC", highlightbackground="#D5DFEE",
                              highlightthickness=1, bd=0)
        source_bar.pack(side="right", padx=(16, 6), pady=3)
        self._acquisition_bar = source_bar
        self._acquisition_bar_width = 0
        font_size = 12 if self.is_large_display else 10
        tk.Label(source_bar, text="ACQUISITION", bg="#F4F7FC", fg="#64748B",
                 font=("Segoe UI", font_size, "bold")).pack(side="left", padx=(0, 8))
        for mode, text in (("visa", "VISA"), ("local", "LOCAL FILES")):
            button = tk.Radiobutton(
                source_bar, text=text, value=mode, variable=self.source_mode_var,
                command=self._source_mode_changed, indicatoron=False, width=11,
                relief="flat", overrelief="flat", bd=0, highlightthickness=0,
                padx=10, pady=5, cursor="hand2", font=("Segoe UI", font_size, "bold"),
            )
            button.pack(side="left", padx=(0 if mode == "visa" else 2, 0))
            button.bind("<Enter>", lambda _event, choice=mode: self._hover_source_button(choice, True))
            button.bind("<Leave>", lambda _event, choice=mode: self._hover_source_button(choice, False))
            self._source_mode_buttons[mode] = button
        self._visa_export_browse_button = ttk.Button(
            source_bar, text="Browse export…", command=self._choose_export_folder,
            style="Secondary.TButton",
        )
        self._visa_export_browse_button.pack(side="left", padx=(10, 0))
        self._visa_export_button = ttk.Button(
            source_bar, text="Export local data", command=self.export_displayed_waveforms,
            style="Primary.TButton", state="disabled",
        )
        self._visa_export_button.pack(side="left", padx=(6, 0))
        self._refresh_source_selector()
        # Measure the VISA layout after Tk has applied its font metrics.  The
        # bar subsequently retains this width in Local Files mode, preventing
        # its left edge (and the ACQUISITION label) from moving when export
        # controls are hidden.
        self.after_idle(self._lock_acquisition_bar_width)
        default_folder = str(DEFAULT_WAVEFORM_DIRECTORY)
        for protocol, address_var, address_label, connect_button in self._source_pages():
            self._source_value_cache["visa"][protocol] = address_var.get()
            self._source_value_cache["local"][protocol] = default_folder
            browse = ttk.Button(address_label.master, text="Browse…", width=11,
                                command=lambda variable=address_var: self._choose_local_data_folder(variable),
                                style="Secondary.TButton")
            browse.grid(row=1, column=3, padx=(8, 0))
            browse.grid_remove()
            self._source_browse_buttons[protocol] = browse
            address_label.configure(text="VISA address:", width=15, anchor="w")
            connect_button.configure(text="Connect", width=17)
            # Keep the grey label cells in the first column exactly aligned:
            # the source label and Output folder label share one fixed width.
            for child in address_label.master.winfo_children():
                grid = child.grid_info()
                if isinstance(child, ttk.Label) and grid.get("row") == 2 and grid.get("column") == 0:
                    child.configure(width=15, anchor="w")

    def _refresh_source_selector(self) -> None:
        selected = self.source_mode_var.get()
        for mode, button in self._source_mode_buttons.items():
            active = mode == selected
            button.configure(bg="#5B5CE2" if active else "#EEF2F8",
                             fg="#FFFFFF" if active else "#475569",
                             activebackground="#4546C5" if active else "#E7E9FF",
                             activeforeground="#FFFFFF" if active else "#312E81",
                             selectcolor="#5B5CE2" if active else "#EEF2F8")
        visible = selected == "visa"
        for control in (self._visa_export_browse_button, self._visa_export_button):
            if control is None:
                continue
            if visible:
                control.pack(side="left", padx=(10 if control is self._visa_export_browse_button else 6, 0))
            else:
                control.pack_forget()

    def _lock_acquisition_bar_width(self) -> None:
        """Reserve the full VISA control width while Local Files is active."""
        bar = getattr(self, "_acquisition_bar", None)
        if bar is None or not bar.winfo_exists():
            return
        # Request sizes are still available for pack_forget widgets, so a
        # later display-scale update can grow the reservation even in Local
        # Files mode.
        child_width = sum(child.winfo_reqwidth() for child in bar.winfo_children())
        # Include pack padding and the frame border that sit outside children.
        static_width = max(0, bar.winfo_reqwidth() - sum(
            child.winfo_reqwidth() for child in bar.winfo_children()))
        required = child_width + static_width
        self._acquisition_bar_width = max(self._acquisition_bar_width, required)
        # Disabling pack propagation without explicitly preserving height
        # collapses the bar to a thin line on Tk/Windows.
        required_height = max(bar.winfo_reqheight(), max(
            (child.winfo_reqheight() for child in bar.winfo_children()), default=1
        ))
        bar.configure(width=self._acquisition_bar_width, height=required_height)
        bar.pack_propagate(False)

    def _hover_source_button(self, mode: str, entering: bool) -> None:
        button = self._source_mode_buttons[mode]
        if mode == self.source_mode_var.get():
            return
        button.configure(bg="#E7E9FF" if entering else "#EEF2F8",
                         fg="#312E81" if entering else "#475569")

    def _choose_local_data_folder(self, variable: tk.StringVar) -> None:
        chosen = filedialog.askdirectory(initialdir=variable.get())
        if chosen:
            variable.set(chosen)

    def _choose_export_folder(self) -> None:
        """Select the destination used by the VISA-to-local-data exporter."""
        chosen = filedialog.askdirectory(initialdir=self.export_folder_var.get())
        if chosen:
            self.export_folder_var.set(chosen)
            self.status_var.set(f"Local-data export folder: {chosen}")

    def export_displayed_waveforms(self) -> None:
        """Save all displayed VISA channels using the Local Data file rule."""
        if self._export_in_progress:
            return
        if self._i2c_cancel is not None or self._other_runs or (
                isinstance(self.scope, TekMSO64) and self.scope.capture_id is not None):
            messagebox.showerror("Scope busy", "Finish the current capture before exporting waveform data.")
            return
        if not isinstance(self.scope, TekMSO64):
            messagebox.showerror("VISA connection required",
                                 "Connect to the oscilloscope in VISA mode before exporting local data.")
            return
        destination = Path(self.export_folder_var.get()).expanduser()
        scope = self.scope
        self._export_in_progress = True
        if self._visa_export_button is not None:
            self._visa_export_button.configure(state="disabled")
        self.status_var.set(f"Exporting displayed scope channels to {destination}…")
        threading.Thread(target=self._export_displayed_waveforms_worker,
                         args=(scope, destination), daemon=True,
                         name="local-waveform-exporter").start()

    def _export_displayed_waveforms_worker(self, scope: TekMSO64, destination: Path) -> None:
        """Read full scope records and persist the exact Local Data format."""
        try:
            with scope.io_lock:
                channels = scope.displayed_channels()
                if not channels:
                    raise RuntimeError("No analogue channel is currently displayed on the scope.")
                waveforms = {source: scope.read_waveform(source) for source in channels}
            destination = destination / f"capture-{uuid.uuid4().hex}"
            destination.mkdir(parents=True, exist_ok=False)
            summary: list[str] = []
            for source, waveform in waveforms.items():
                self.events.put(("export_status", f"Saving {source} to {destination}…"))
                np.save(destination / f"{source.lower()}_time.npy", waveform.time, allow_pickle=False)
                np.save(destination / f"{source.lower()}_volts.npy", waveform.volts, allow_pickle=False)
                summary.append(f"{source} ({waveform.time.size:,} samples)")
            self.events.put(("export_done", (destination, tuple(summary))))
        except Exception as error:
            LOG.exception("Local waveform export failed")
            self.events.put(("export_error", error))

    def _source_mode_changed(self) -> None:
        if self._connect_in_progress or self._i2c_cancel is not None or self._other_runs or self._export_in_progress:
            self.source_mode_var.set(self._last_source_mode)
            self.status_var.set("Finish or stop the current measurement before changing source.")
            return
        mode = self.source_mode_var.get()
        if mode not in {"visa", "local"}:
            return
        for protocol, address_var, _label, _button in self._source_pages():
            self._source_value_cache[self._last_source_mode][protocol] = address_var.get()
            address_var.set(self._source_value_cache[mode][protocol])
        self._last_source_mode = mode
        self._refresh_source_selector()
        is_local = mode == "local"
        for protocol, _address_var, address_label, connect_button in self._source_pages():
            address_label.configure(text="Data folder:" if is_local else "Scope IP address:")
            connect_button.configure(text="Load local data" if is_local else "Connect", width=17)
            if is_local:
                self._source_browse_buttons[protocol].grid()
            else:
                self._source_browse_buttons[protocol].grid_remove()
        self._disconnect_source()
        self.status_var.set("Select a saved waveform folder, then load local data." if is_local
                            else "Enter a VISA address, then connect to the MSO64.")

    def _disconnect_source(self) -> None:
        if self.scope is not None:
            try:
                self.scope.close()
            except Exception:
                LOG.warning("Could not close the previous waveform source.", exc_info=True)
        self.scope = None
        self.viewer_data.clear()
        self._i2c_viewer_mapping = None
        if self.embedded_viewer is not None and self.embedded_viewer.winfo_exists():
            self.embedded_viewer.clear_waveform_source()
        self._refresh_script_runner_scope_state()
        if self._visa_export_button is not None:
            self._visa_export_button.configure(state="disabled")
        for button_name in ("run_button", "i3c_run_button", "spi_run_button", "qspi_run_button",
                            "jtag_run_button", "uart_run_button", "vga_run_button", "sgpio_run_button",
                            "pesti_run_button"):
            getattr(self, button_name).configure(state="disabled")

    def _update_protocol_scrollregion(self, _event: tk.Event | None = None) -> None:
        self._protocol_canvas.configure(scrollregion=self._protocol_canvas.bbox("all"))

    def _resize_protocol_shell(self, event: tk.Event) -> None:
        self._protocol_canvas.itemconfigure(self._protocol_shell_window, width=event.width)
        self._update_protocol_scrollregion()

    def _remove_waveform_viewer_buttons(self) -> None:
        """The permanent bottom panel replaces every per-protocol popup button."""
        def remove_from(parent: tk.Misc) -> None:
            for child in tuple(parent.winfo_children()):
                remove_from(child)
                if isinstance(child, ttk.Button) and "waveform viewer" in str(child.cget("text")).lower():
                    child.destroy()
        remove_from(self.protocol_tabs.pages)

    def _remove_protocol_headers(self) -> None:
        """Hide the title/banner row on every protocol page, including its gap."""
        def remove_from(parent: tk.Misc) -> None:
            for child in tuple(parent.winfo_children()):
                remove_from(child)
                if isinstance(child, ttk.Frame) and str(child.cget("style")) == "Header.TFrame":
                    child.grid_remove()
        remove_from(self.protocol_tabs.pages)

    def _build_pinned_protocol_status(self) -> None:
        """Create the one status surface that is always visible in Main GUI."""
        self.protocol_status_label = ttk.Label(
            self.protocol_status_host, textvariable=self.status_var,
            style="Status.TLabel", anchor="w", wraplength=1600,
        )
        self.protocol_status_label.grid(row=0, column=0, sticky="ew")
        self.protocol_status_host.bind("<Configure>", self._resize_pinned_status, add="+")

    def _resize_pinned_status(self, event: tk.Event) -> None:
        """Wrap status text inside the fixed status band rather than clipping it."""
        label = getattr(self, "protocol_status_label", None)
        if label is not None and label.winfo_exists():
            label.configure(wraplength=max(280, event.width - 28))

    def _remove_protocol_status_labels(self) -> None:
        """Replace per-page footer status labels with the pinned status band."""
        def remove_from(parent: tk.Misc) -> None:
            for child in tuple(parent.winfo_children()):
                remove_from(child)
                if isinstance(child, ttk.Label) and str(child.cget("style")) == "Status.TLabel":
                    child.grid_remove()
        remove_from(self.protocol_tabs.pages)

    def _set_pinned_protocol_status(self, protocol: str) -> None:
        variables = {
            "I2C": self.status_var,
            "I3C": self.i3c_status_var,
            "SPI": self.spi_status_var,
            "QSPI": self.qspi_status_var,
            "JTAG": self.jtag_status_var,
            "UART": self.uart_status_var,
            "VGA": self.vga_status_var,
            "SGPIO": self.sgpio_status_var,
            "PESTI": self.pesti_status_var,
        }
        status_var = variables.get(self._protocol_key(protocol), self.status_var)
        label = getattr(self, "protocol_status_label", None)
        if label is not None and label.winfo_exists():
            label.configure(textvariable=status_var)

    def _protocol_changed(self, protocol: str) -> None:
        # Merely selecting a protocol must not acquire/read any waveform.
        # The user explicitly loads data through that protocol's local/VISA
        # control, which then calls _autoload_active_waveform().
        for child in self.viewer_host.winfo_children():
            child.destroy()
        self.embedded_viewer = None
        self._set_pinned_protocol_status(protocol)
        key = self._protocol_key(protocol)
        ttk.Label(self.viewer_host, text=f"{key} Waveform Viewer", style="Section.TLabel").pack(anchor="w", padx=12, pady=(12, 2))
        ttk.Label(self.viewer_host, text="Connect to the source, then press Load waveform.", style="Status.TLabel").pack(fill="x", padx=12, pady=(0, 12))

    def _autoload_active_waveform(self) -> None:
        self.after_idle(lambda: self._autoload_waveform(self._protocol_key(self.protocol_tabs.current_text())))

    @staticmethod
    def _protocol_key(label: str) -> str:
        """Map the display label (I²C) to the analysis dictionary key (I2C)."""
        known = {"I3C", "SPI", "QSPI", "JTAG", "UART", "VGA", "SGPIO", "PESTI"}
        return label if label in known else "I2C"

    def _autoload_waveform(self, protocol: str) -> None:
        if self.scope is not None:
            self.open_waveform_viewer(protocol, show_error=False)

    def _build_vga_tab(self,notebook:ProtocolTabSwitcher)->None:
        page=ttk.Frame(notebook.pages,padding=14,style="App.TFrame");notebook.add(page,text="VGA");page.columnconfigure(1,weight=1);page.columnconfigure(5,weight=1)
        h=ttk.Frame(page,padding=(14,12),style="Header.TFrame");h.grid(row=0,column=0,columnspan=6,sticky="ew",pady=(0,14));ttk.Label(h,text="VGA Electrical Measurement",style="Header.TLabel").grid(row=0,column=0,sticky="w")
        self.vga_address_var=tk.StringVar(value=self.address_var.get());self.vga_output_var=tk.StringVar(value=str(Path.cwd()/"vga_results"));self.vga_address_label=ttk.Label(page,text="VISA address:");self.vga_address_label.grid(row=1,column=0,sticky="w");ttk.Entry(page,textvariable=self.vga_address_var).grid(row=1,column=1,sticky="ew");self.vga_connect_button=ttk.Button(page,text="Connect",command=self.connect_vga_scope,style="Secondary.TButton");self.vga_connect_button.grid(row=1,column=2,padx=(8,0));ttk.Label(page,text="Output folder:").grid(row=2,column=0,sticky="w");ttk.Entry(page,textvariable=self.vga_output_var).grid(row=2,column=1,columnspan=2,sticky="ew");ttk.Button(page,text="Browse…",command=self.choose_vga_output,style="Secondary.TButton").grid(row=2,column=3,padx=(8,0));ttk.Button(page,text="Custom specs…",command=self.edit_vga_custom_specs,style="Secondary.TButton").grid(row=2,column=4,padx=(8,0));ttk.Button(page,text="Waveform viewer…",command=lambda:self.open_waveform_viewer("VGA"),style="Secondary.TButton").grid(row=2,column=5,padx=(8,0))
        for c,t in enumerate(("Use","Net","Scope","Signal","Test point")):ttk.Label(page,text=t,style="Section.TLabel").grid(row=4,column=c,sticky="w")
        self.vga_channel_rows=[]
        defaults=(
            ("VGA_R_CON", "CH1", "R", True),
            ("VGA_G_CON", "CH2", "G", True),
            ("VGA_B_CON", "CH3", "B", True),
            ("VGA_HSYNC_CON", "CH4", "HSYNC", True),
            # MSO64 has four analogue inputs, so VSYNC is visible in the
            # report map but starts disabled until its probe is connected.
            ("VGA_VSYNC_CON", "CH1", "VSYNC", False),
        )
        for r,(n,s,k,enabled) in enumerate(defaults,5):self.vga_channel_rows.append(self._vga_row(page,r,n,s,k,enabled))
        self.vga_run_button=ttk.Button(page,text="Measure captured VGA",command=self.run_vga_measurement,state="disabled",style="Primary.TButton");self.vga_run_button.grid(row=10,column=0,pady=(20,0),sticky="w");self.vga_status_var=tk.StringVar(value="Connect then measure VGA RGB/Sync levels.");ttk.Label(page,textvariable=self.vga_status_var,style="Status.TLabel").grid(row=11,column=0,columnspan=6,sticky="ew")
    def _vga_row(self,page,row,n,s,k,enabled=True):
        use,name,scope,signal,loc=tk.BooleanVar(value=enabled),tk.StringVar(value=n),tk.StringVar(value=s),tk.StringVar(value=k),tk.StringVar(value=n)
        ttk.Checkbutton(page,text="Use",variable=use,style="Use.TCheckbutton").grid(row=row,column=0);ttk.Entry(page,textvariable=name).grid(row=row,column=1,sticky="ew");ttk.Combobox(page,textvariable=scope,values=["CH1","CH2","CH3","CH4"],width=6,state="readonly").grid(row=row,column=2);ttk.Combobox(page,textvariable=signal,values=["R","G","B","HSYNC","VSYNC"],width=7,state="readonly").grid(row=row,column=3);ttk.Entry(page,textvariable=loc).grid(row=row,column=4,columnspan=2,sticky="ew");return {"use":use,"name":name,"scope":scope,"signal":signal,"location":loc}

    def _build_pesti_tab(self, notebook: ProtocolTabSwitcher) -> None:
        page = ttk.Frame(notebook.pages, padding=14, style="App.TFrame"); notebook.add(page, text="PESTI")
        page.columnconfigure(1, weight=1); page.columnconfigure(5, weight=1)
        header = ttk.Frame(page, padding=(14, 12), style="Header.TFrame"); header.grid(row=0, column=0, columnspan=6, sticky="ew", pady=(0, 14))
        ttk.Label(header, text="PESTI Electrical & AC Timing", style="Header.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="M-PESTI 250 kbaud UART frame, turnaround and BREAK measurement", style="HeaderSub.TLabel").grid(row=1, column=0, sticky="w")
        self.pesti_address_var = tk.StringVar(value=self.address_var.get()); self.pesti_output_var = tk.StringVar(value=str(Path.cwd() / "pesti_results"))
        self.pesti_address_label = ttk.Label(page, text="VISA address:"); self.pesti_address_label.grid(row=1, column=0, sticky="w")
        ttk.Entry(page, textvariable=self.pesti_address_var, width=42).grid(row=1, column=1, sticky="ew")
        self.pesti_connect_button = ttk.Button(page, text="Connect", command=self.connect_pesti_scope, style="Secondary.TButton"); self.pesti_connect_button.grid(row=1, column=2, padx=(8, 0))
        ttk.Label(page, text="Output folder:").grid(row=2, column=0, sticky="w", pady=(10, 0)); ttk.Entry(page, textvariable=self.pesti_output_var).grid(row=2, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(page, text="Browse...", command=self.choose_pesti_output, style="Secondary.TButton").grid(row=2, column=3, padx=(8, 0), pady=(10, 0))
        ttk.Button(page, text="Custom specs...", command=self.edit_pesti_custom_specs, style="Secondary.TButton").grid(row=2, column=4, padx=(8, 0), pady=(10, 0))
        ttk.Button(page, text="Waveform viewer...", command=lambda: self.open_waveform_viewer("PESTI"), style="Secondary.TButton").grid(row=2, column=5, padx=(8, 0), pady=(10, 0))
        ttk.Label(page, text="PESTI probe map", style="Section.TLabel").grid(row=3, column=0, sticky="w", pady=(20, 2))
        ttk.Label(page, text="Use Initiator and Target locations when both ends of the PESTI wire are captured.").grid(row=3, column=1, columnspan=5, sticky="e", pady=(20, 2))
        for column, text in enumerate(("Include", "Report signal name", "Scope", "Endpoint", "Probe location")):
            ttk.Label(page, text=text, style="Section.TLabel").grid(row=4, column=column, sticky="w", padx=3)
        self.pesti_channel_rows = []
        for row, (name, source, endpoint) in enumerate((("PESTI_INITIATOR", "CH1", "Initiator"), ("PESTI_TARGET", "CH2", "Target")), 5): self.pesti_channel_rows.append(self._pesti_channel_row(page, row, name, source, endpoint))
        self.pesti_run_button = ttk.Button(page, text="Measure captured PESTI frame", command=self.run_pesti_measurement, state="disabled", style="Primary.TButton"); self.pesti_run_button.grid(row=8, column=0, pady=(20, 0), sticky="w")
        self.pesti_status_var = tk.StringVar(value="Map the PESTI endpoints, connect to the MSO64, then measure."); ttk.Label(page, textvariable=self.pesti_status_var, style="Status.TLabel", wraplength=1050).grid(row=9, column=0, columnspan=6, sticky="ew", pady=(12, 0))

    def _pesti_channel_row(self, page, row, name, source, endpoint):
        use, label, scope, role, location = tk.BooleanVar(value=True), tk.StringVar(value=name), tk.StringVar(value=source), tk.StringVar(value=endpoint), tk.StringVar(value=name)
        ttk.Checkbutton(page, text="Use", variable=use, style="Use.TCheckbutton").grid(row=row, column=0)
        ttk.Entry(page, textvariable=label).grid(row=row, column=1, sticky="ew", padx=3); ttk.Combobox(page, textvariable=scope, values=["CH1", "CH2", "CH3", "CH4"], width=6, state="readonly").grid(row=row, column=2, padx=3)
        ttk.Combobox(page, textvariable=role, values=["Initiator", "Target"], width=10, state="readonly").grid(row=row, column=3, padx=3); ttk.Entry(page, textvariable=location).grid(row=row, column=4, columnspan=2, sticky="ew", padx=3)
        return {"use": use, "name": label, "scope": scope, "endpoint": role, "location": location}

    def _build_sgpio_tab(self, notebook: ProtocolTabSwitcher) -> None:
        page = ttk.Frame(notebook.pages, padding=14, style="App.TFrame")
        notebook.add(page, text="SGPIO")
        page.columnconfigure(1, weight=1); page.columnconfigure(5, weight=1)
        header = ttk.Frame(page, padding=(14, 12), style="Header.TFrame")
        header.grid(row=0, column=0, columnspan=6, sticky="ew", pady=(0, 14))
        ttk.Label(header, text="SGPIO Electrical Timing", style="Header.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="M-PIC SGPIO: SCLK, SLOAD, SDI and SDO measurement/report", style="HeaderSub.TLabel").grid(row=1, column=0, sticky="w")
        self.sgpio_address_var = tk.StringVar(value=self.address_var.get())
        self.sgpio_output_var = tk.StringVar(value=str(Path.cwd() / "sgpio_results"))
        self.sgpio_address_label = ttk.Label(page, text="VISA address:")
        self.sgpio_address_label.grid(row=1, column=0, sticky="w")
        ttk.Entry(page, textvariable=self.sgpio_address_var, width=42).grid(row=1, column=1, sticky="ew")
        self.sgpio_connect_button = ttk.Button(page, text="Connect", command=self.connect_sgpio_scope, style="Secondary.TButton")
        self.sgpio_connect_button.grid(row=1, column=2, padx=(8, 0))
        ttk.Label(page, text="Output folder:").grid(row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(page, textvariable=self.sgpio_output_var).grid(row=2, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(page, text="Browse...", command=self.choose_sgpio_output, style="Secondary.TButton").grid(row=2, column=3, padx=(8, 0), pady=(10, 0))
        ttk.Button(page, text="Custom specs...", command=self.edit_sgpio_custom_specs, style="Secondary.TButton").grid(row=2, column=4, padx=(8, 0), pady=(10, 0))
        ttk.Button(page, text="Waveform viewer...", command=lambda: self.open_waveform_viewer("SGPIO"), style="Secondary.TButton").grid(row=2, column=5, padx=(8, 0), pady=(10, 0))
        ttk.Label(page, text="SGPIO probe map", style="Section.TLabel").grid(row=3, column=0, sticky="w", pady=(20, 2))
        ttk.Label(page, text="Map the four SGPIO signals at both HPM (Master) and PDB (Slave) sides. Frequency is measured on each side's SCLK only.").grid(row=3, column=1, columnspan=5, sticky="e", pady=(20, 2))
        for column, text in enumerate(("Include", "Report signal name", "Scope", "Signal", "Driver", "Probe location")):
            ttk.Label(page, text=text, style="Section.TLabel").grid(row=4, column=column, sticky="w", padx=3)
        self.sgpio_channel_rows: list[dict[str, object]] = []
        defaults = (
            ("CPLD_PDB_SGPIO_CLK",  "CH1", "SCLK",  "Master"),
            ("PDB_CPLD_SGPIO_IN",   "CH2", "SDI",   "Master"),
            ("CPLD_PDB_SGPIO_OUT",  "CH3", "SDO",   "Master"),
            ("CPLD_PDB_SGPIO_LOAD", "CH4", "SLOAD", "Master"),
            ("SGPIO_CK_R",          "CH1", "SCLK",  "Slave"),
            ("SGPIO_DI_R",          "CH2", "SDI",   "Slave"),
            ("SGPIO_DO_R",          "CH3", "SDO",   "Slave"),
            ("SGPIO_LD_R",          "CH4", "SLOAD", "Slave"),
        )
        for row, (name, source, signal, driver) in enumerate(defaults, 5):
            self.sgpio_channel_rows.append(self._sgpio_channel_row(page, row, name, source, signal, driver))
        self.sgpio_run_button = ttk.Button(page, text="Measure captured SGPIO frame", command=self.run_sgpio_measurement, state="disabled", style="Primary.TButton")
        self.sgpio_run_button.grid(row=13, column=0, pady=(20, 0), sticky="w")
        self.sgpio_status_var = tk.StringVar(value="Map the SGPIO capture, connect to the MSO64, then measure.")
        ttk.Label(page, textvariable=self.sgpio_status_var, style="Status.TLabel", wraplength=1050).grid(row=14, column=0, columnspan=6, sticky="ew", pady=(12, 0))

    def _sgpio_channel_row(self, page: ttk.Frame, row: int, name: str, source: str, signal: str, driver: str) -> dict[str, object]:
        use, label, scope = tk.BooleanVar(value=True), tk.StringVar(value=name), tk.StringVar(value=source)
        kind, role, location = tk.StringVar(value=signal), tk.StringVar(value=driver), tk.StringVar(value=name)
        ttk.Checkbutton(page, text="Use", variable=use, style="Use.TCheckbutton").grid(row=row, column=0, padx=(0, 4))
        ttk.Entry(page, textvariable=label).grid(row=row, column=1, sticky="ew", padx=3)
        ttk.Combobox(page, textvariable=scope, values=["CH1", "CH2", "CH3", "CH4"], width=6, state="readonly").grid(row=row, column=2, padx=3)
        ttk.Combobox(page, textvariable=kind, values=["SCLK", "SLOAD", "SDI", "SDO"], width=8, state="readonly").grid(row=row, column=3, padx=3)
        ttk.Combobox(page, textvariable=role, values=["Master", "Slave"], width=9, state="readonly").grid(row=row, column=4, padx=3)
        ttk.Entry(page, textvariable=location).grid(row=row, column=5, sticky="ew", padx=3)
        return {"use": use, "name": label, "scope": scope, "signal": kind, "driver": role, "location": location}

    def _build_uart_tab(self,notebook:ProtocolTabSwitcher)->None:
        page=ttk.Frame(notebook.pages,padding=14,style="App.TFrame");notebook.add(page,text="UART");page.columnconfigure(1,weight=1);page.columnconfigure(5,weight=1)
        h=ttk.Frame(page,padding=(14,12),style="Header.TFrame");h.grid(row=0,column=0,columnspan=6,sticky="ew",pady=(0,14));ttk.Label(h,text="UART Electrical Levels",style="Header.TLabel").grid(row=0,column=0,sticky="w")
        self.uart_address_var=tk.StringVar(value=self.address_var.get());self.uart_output_var=tk.StringVar(value=str(Path.cwd()/"uart_results"));self.uart_address_label=ttk.Label(page,text="VISA address:");self.uart_address_label.grid(row=1,column=0,sticky="w");ttk.Entry(page,textvariable=self.uart_address_var).grid(row=1,column=1,sticky="ew");self.uart_connect_button=ttk.Button(page,text="Connect",command=self.connect_uart_scope,style="Secondary.TButton");self.uart_connect_button.grid(row=1,column=2,padx=(8,0));ttk.Label(page,text="Output folder:").grid(row=2,column=0,sticky="w");ttk.Entry(page,textvariable=self.uart_output_var).grid(row=2,column=1,columnspan=2,sticky="ew");ttk.Button(page,text="Browse…",command=self.choose_uart_output,style="Secondary.TButton").grid(row=2,column=3,padx=(8,0));ttk.Button(page,text="Custom specs…",command=self.edit_uart_custom_specs,style="Secondary.TButton").grid(row=2,column=4,padx=(8,0));ttk.Button(page,text="Waveform viewer…",command=lambda:self.open_waveform_viewer("UART"),style="Secondary.TButton").grid(row=2,column=5,padx=(8,0))
        for c,t in enumerate(("Use","Net","Scope","Direction","Voltage","Probe point")):ttk.Label(page,text=t,style="Section.TLabel").grid(row=4,column=c,sticky="w")
        self.uart_channel_rows=[]
        for r,(n,s,d) in enumerate((("UART_TX","CH1","TX"),("UART_RX","CH2","RX")),5):self.uart_channel_rows.append(self._uart_row(page,r,n,s,d))
        self.uart_run_button=ttk.Button(page,text="Measure captured UART",command=self.run_uart_measurement,state="disabled",style="Primary.TButton");self.uart_run_button.grid(row=8,column=0,pady=(20,0),sticky="w");self.uart_status_var=tk.StringVar(value="Connect then measure UART voltage levels.");ttk.Label(page,textvariable=self.uart_status_var,style="Status.TLabel").grid(row=9,column=0,columnspan=6,sticky="ew",pady=(12,0))
    def _uart_row(self,page,row,n,s,d):
        use,name,scope,direction,level,loc=tk.BooleanVar(value=True),tk.StringVar(value=n),tk.StringVar(value=s),tk.StringVar(value=d),tk.StringVar(value="1.8V"),tk.StringVar(value=n)
        ttk.Checkbutton(page,text="Use",variable=use,style="Use.TCheckbutton").grid(row=row,column=0);ttk.Entry(page,textvariable=name).grid(row=row,column=1,sticky="ew");ttk.Combobox(page,textvariable=scope,values=["CH1","CH2","CH3","CH4"],width=6,state="readonly").grid(row=row,column=2);ttk.Combobox(page,textvariable=direction,values=["TX","RX"],width=6,state="readonly").grid(row=row,column=3);ttk.Combobox(page,textvariable=level,values=["1.2V","1.5V","1.8V","2.5V","3.3V"],width=6,state="readonly").grid(row=row,column=4);ttk.Entry(page,textvariable=loc).grid(row=row,column=5,sticky="ew");return {"use":use,"name":name,"scope":scope,"direction":direction,"level":level,"location":loc}

    def _build_jtag_tab(self,notebook:ProtocolTabSwitcher)->None:
        page=ttk.Frame(notebook.pages,padding=14,style="App.TFrame");notebook.add(page,text="JTAG");page.columnconfigure(1,weight=1);page.columnconfigure(5,weight=1)
        h=ttk.Frame(page,padding=(14,12),style="Header.TFrame");h.grid(row=0,column=0,columnspan=6,sticky="ew",pady=(0,14));ttk.Label(h,text="JTAG Electrical Timing",style="Header.TLabel").grid(row=0,column=0,sticky="w");ttk.Label(h,text="TCK/TMS/TDI/TDO timing report and waveform plots",style="HeaderSub.TLabel").grid(row=1,column=0,sticky="w")
        self.jtag_address_var=tk.StringVar(value=self.address_var.get());self.jtag_output_var=tk.StringVar(value=str(Path.cwd()/"jtag_results"));self.jtag_address_label=ttk.Label(page,text="VISA address:");self.jtag_address_label.grid(row=1,column=0,sticky="w");ttk.Entry(page,textvariable=self.jtag_address_var).grid(row=1,column=1,sticky="ew");self.jtag_connect_button=ttk.Button(page,text="Connect",command=self.connect_jtag_scope,style="Secondary.TButton");self.jtag_connect_button.grid(row=1,column=2,padx=(8,0));ttk.Label(page,text="Output folder:").grid(row=2,column=0,sticky="w",pady=(10,0));ttk.Entry(page,textvariable=self.jtag_output_var).grid(row=2,column=1,columnspan=2,sticky="ew",pady=(10,0));ttk.Button(page,text="Browse…",command=self.choose_jtag_output,style="Secondary.TButton").grid(row=2,column=3,padx=(8,0),pady=(10,0));ttk.Button(page,text="Custom specs…",command=self.edit_jtag_custom_specs,style="Secondary.TButton").grid(row=2,column=4,padx=(8,0),pady=(10,0))
        ttk.Button(page,text="Waveform viewer...",command=lambda:self.open_waveform_viewer("JTAG"),style="Secondary.TButton").grid(row=2,column=5,padx=(8,0),pady=(10,0))
        for c,t in enumerate(("Include","Signal name","Scope","JTAG signal","Direction","Probe location")):ttk.Label(page,text=t,style="Section.TLabel").grid(row=4,column=c,sticky="w")
        self.jtag_channel_rows=[]
        defaults=(("JTAG_TCK","CH1","TCK","Write",True),("JTAG_TMS","CH2","TMS","Write",True),("JTAG_TDI","CH3","TDI","Write",True),("JTAG_TDO","CH4","TDO","Read",True),("JTAG_TRST","CH1","TRST","Write",False),("JTAG_SRST","CH2","SRST","Write",False))
        for r,(n,s,k,d,enabled) in enumerate(defaults,5):self.jtag_channel_rows.append(self._jtag_row(page,r,n,s,k,d,enabled))
        self.jtag_run_button=ttk.Button(page,text="Measure captured JTAG frame",command=self.run_jtag_measurement,state="disabled",style="Primary.TButton");self.jtag_run_button.grid(row=11,column=0,pady=(20,0),sticky="w");self.jtag_status_var=tk.StringVar(value="Map and enable TRST/SRST when those reset lines are captured.");ttk.Label(page,textvariable=self.jtag_status_var,style="Status.TLabel",wraplength=1000).grid(row=12,column=0,columnspan=6,sticky="ew",pady=(12,0))
    def _jtag_row(self,page,row,n,s,k,d,enabled=True):
        use,name,scope,kind,direction,loc=tk.BooleanVar(value=enabled),tk.StringVar(value=n),tk.StringVar(value=s),tk.StringVar(value=k),tk.StringVar(value=d),tk.StringVar(value=n)
        ttk.Checkbutton(page,text="Use",variable=use,style="Use.TCheckbutton").grid(row=row,column=0);ttk.Entry(page,textvariable=name).grid(row=row,column=1,sticky="ew");ttk.Combobox(page,textvariable=scope,values=["CH1","CH2","CH3","CH4"],width=6,state="readonly").grid(row=row,column=2);ttk.Combobox(page,textvariable=kind,values=["TCK","TMS","TDI","TDO","TRST","SRST"],width=7,state="readonly").grid(row=row,column=3);ttk.Combobox(page,textvariable=direction,values=["Write","Read"],width=7,state="readonly").grid(row=row,column=4);ttk.Entry(page,textvariable=loc).grid(row=row,column=5,sticky="ew");return {"use":use,"name":name,"scope":scope,"signal":kind,"direction":direction,"location":loc}

    def _build_qspi_tab(self, notebook: ProtocolTabSwitcher) -> None:
        page = ttk.Frame(notebook.pages, padding=14, style="App.TFrame"); notebook.add(page, text="QSPI")
        page.columnconfigure(1, weight=1); page.columnconfigure(5, weight=1)
        header = ttk.Frame(page, padding=(14, 12), style="Header.TFrame"); header.grid(row=0, column=0, columnspan=6, sticky="ew", pady=(0, 14)); header.columnconfigure(0, weight=1)
        ttk.Label(header, text="QSPI Electrical Timing", style="Header.TLabel").grid(row=0, column=0, sticky="w"); ttk.Label(header, text="Automatic single/dual/quad lane and CPOL/CPHA mode detection", style="HeaderSub.TLabel").grid(row=1, column=0, sticky="w")
        self.qspi_address_var = tk.StringVar(value=self.address_var.get()); self.qspi_output_var = tk.StringVar(value=str(Path.cwd() / "qspi_results")); self.qspi_address_label = ttk.Label(page, text="VISA address:"); self.qspi_address_label.grid(row=1, column=0, sticky="w")
        ttk.Entry(page, textvariable=self.qspi_address_var).grid(row=1, column=1, sticky="ew"); self.qspi_connect_button = ttk.Button(page, text="Connect", command=self.connect_qspi_scope, style="Secondary.TButton"); self.qspi_connect_button.grid(row=1, column=2, padx=(8,0))
        ttk.Label(page, text="Output folder:").grid(row=2, column=0, sticky="w", pady=(10,0)); ttk.Entry(page, textvariable=self.qspi_output_var).grid(row=2, column=1, columnspan=2, sticky="ew", pady=(10,0)); ttk.Button(page, text="Browse…", command=self.choose_qspi_output, style="Secondary.TButton").grid(row=2,column=3,padx=(8,0),pady=(10,0)); ttk.Button(page,text="Custom specs…",command=self.edit_qspi_custom_specs,style="Secondary.TButton").grid(row=2,column=4,padx=(8,0),pady=(10,0))
        ttk.Label(page, text="QSPI probe map", style="Section.TLabel").grid(row=3,column=0,sticky="w",pady=(20,2)); ttk.Label(page,text="Use IO0 plus any observed IO1–IO3 lanes; enable Write or Read specs per row.").grid(row=3,column=1,columnspan=5,sticky="e",pady=(20,2))
        ttk.Button(page,text="Waveform viewer...",command=lambda:self.open_waveform_viewer("QSPI"),style="Secondary.TButton").grid(row=2,column=5,padx=(8,0),pady=(10,0))
        for col,text in enumerate(("Include","Report signal name","Scope","Signal","Direction","Measure point")): ttk.Label(page,text=text,style="Section.TLabel").grid(row=4,column=col,sticky="w",padx=3)
        self.qspi_channel_rows=[]
        defaults=(("QSPI_CLK","CH1","CLK",True),("QSPI_CS","CH2","CS",True),("QSPI_IO0","CH3","IO0",True),("QSPI_IO1","CH4","IO1",True),("QSPI_IO2","CH1","IO2",False),("QSPI_IO3","CH2","IO3",False))
        for row,(name,source,signal,enabled) in enumerate(defaults,5): self.qspi_channel_rows.append(self._qspi_channel_row(page,row,name,source,signal,enabled))
        self.qspi_run_button=ttk.Button(page,text="Measure captured QSPI frame",command=self.run_qspi_measurement,state="disabled",style="Primary.TButton"); self.qspi_run_button.grid(row=11,column=0,pady=(20,0),sticky="w"); self.qspi_status_var=tk.StringVar(value="Connect to the MSO64, then measure a captured QSPI frame."); ttk.Label(page,textvariable=self.qspi_status_var,style="Status.TLabel",wraplength=1000).grid(row=12,column=0,columnspan=6,sticky="ew",pady=(12,0))

    def _qspi_channel_row(self, page: ttk.Frame, row: int, name: str, source: str, signal: str, enabled: bool) -> dict[str, object]:
        use,label,scope,kind,direction,location=tk.BooleanVar(value=enabled),tk.StringVar(value=name),tk.StringVar(value=source),tk.StringVar(value=signal),tk.StringVar(value="Write"),tk.StringVar(value=name)
        ttk.Checkbutton(page,text="Use",variable=use,style="Use.TCheckbutton").grid(row=row,column=0); ttk.Entry(page,textvariable=label).grid(row=row,column=1,sticky="ew",padx=3); ttk.Combobox(page,textvariable=scope,values=["CH1","CH2","CH3","CH4"],width=6,state="readonly").grid(row=row,column=2,padx=3); ttk.Combobox(page,textvariable=kind,values=["CLK","CS","IO0","IO1","IO2","IO3"],width=7,state="readonly").grid(row=row,column=3,padx=3); ttk.Combobox(page,textvariable=direction,values=["Write","Read"],width=7,state="readonly").grid(row=row,column=4,padx=3); ttk.Entry(page,textvariable=location).grid(row=row,column=5,sticky="ew",padx=3)
        return {"use":use,"name":label,"scope":scope,"signal":kind,"direction":direction,"location":location}

    def _build_spi_tab(self, notebook: ProtocolTabSwitcher) -> None:
        page = ttk.Frame(notebook.pages, padding=14, style="App.TFrame"); notebook.add(page, text="SPI")
        page.columnconfigure(1, weight=1); page.columnconfigure(5, weight=1)
        header = ttk.Frame(page, padding=(14, 12), style="Header.TFrame"); header.grid(row=0, column=0, columnspan=6, sticky="ew", pady=(0, 14)); header.columnconfigure(0, weight=1)
        ttk.Label(header, text="SPI Electrical Timing", style="Header.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="MSO64 capture • automatic CPOL/CPHA mode detection • report and waveform plots", style="HeaderSub.TLabel").grid(row=1, column=0, sticky="w")
        self.spi_address_var = tk.StringVar(value=self.address_var.get()); self.spi_output_var = tk.StringVar(value=str(Path.cwd() / "spi_results"))
        self.spi_address_label = ttk.Label(page, text="VISA address:"); self.spi_address_label.grid(row=1, column=0, sticky="w")
        ttk.Entry(page, textvariable=self.spi_address_var, width=42).grid(row=1, column=1, sticky="ew")
        self.spi_connect_button = ttk.Button(page, text="Connect", command=self.connect_spi_scope, style="Secondary.TButton"); self.spi_connect_button.grid(row=1, column=2, padx=(8, 0))
        ttk.Label(page, text="Output folder:").grid(row=2, column=0, sticky="w", pady=(10, 0)); ttk.Entry(page, textvariable=self.spi_output_var).grid(row=2, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(page, text="Browse…", command=self.choose_spi_output, style="Secondary.TButton").grid(row=2, column=3, padx=(8, 0), pady=(10, 0)); ttk.Button(page, text="Custom specs…", command=self.edit_spi_custom_specs, style="Secondary.TButton").grid(row=2, column=4, padx=(8, 0), pady=(10, 0))
        ttk.Button(page, text="Waveform viewer…", command=lambda: self.open_waveform_viewer("SPI"), style="Secondary.TButton").grid(row=2, column=5, padx=(8, 0), pady=(10, 0))
        ttk.Label(page, text="SPI probe map", style="Section.TLabel").grid(row=3, column=0, sticky="w", pady=(20, 2)); ttk.Label(page, text="Assign CLK, active-low CS, MOSI and optional MISO. Mode is inferred from the selected waveform.").grid(row=3, column=1, columnspan=5, sticky="e", pady=(20, 2))
        for col, text in enumerate(("Include", "Report signal name", "Scope", "Signal", "Measure point")): ttk.Label(page, text=text, style="Section.TLabel").grid(row=4, column=col, sticky="w", padx=3)
        self.spi_channel_rows: list[dict[str, object]] = []
        for row, (name, source, signal) in enumerate((("SPI_CLK", "CH1", "CLK"), ("SPI_CS", "CH2", "CS"), ("SPI_MOSI", "CH3", "MOSI"), ("SPI_MISO", "CH4", "MISO")), 5): self.spi_channel_rows.append(self._spi_channel_row(page, row, name, source, signal))
        self.spi_run_button = ttk.Button(page, text="Measure captured SPI frame", command=self.run_spi_measurement, state="disabled", style="Primary.TButton"); self.spi_run_button.grid(row=9, column=0, pady=(20, 0), sticky="w")
        self.spi_status_var = tk.StringVar(value="Connect to the MSO64, then measure a captured SPI frame."); ttk.Label(page, textvariable=self.spi_status_var, style="Status.TLabel", wraplength=1000).grid(row=10, column=0, columnspan=6, sticky="ew", pady=(12, 0))

    def _spi_channel_row(self, page: ttk.Frame, row: int, name: str, source: str, signal: str) -> dict[str, object]:
        use, label, scope, kind, location = tk.BooleanVar(value=True), tk.StringVar(value=name), tk.StringVar(value=source), tk.StringVar(value=signal), tk.StringVar(value=name)
        ttk.Checkbutton(page, text="Use", variable=use, style="Use.TCheckbutton").grid(row=row, column=0); ttk.Entry(page, textvariable=label).grid(row=row, column=1, sticky="ew", padx=3)
        ttk.Combobox(page, textvariable=scope, values=["CH1", "CH2", "CH3", "CH4"], width=6, state="readonly").grid(row=row, column=2, padx=3); ttk.Combobox(page, textvariable=kind, values=["CLK", "CS", "MOSI", "MISO"], width=8, state="readonly").grid(row=row, column=3, padx=3); ttk.Entry(page, textvariable=location).grid(row=row, column=4, columnspan=2, sticky="ew", padx=3)
        return {"use": use, "name": label, "scope": scope, "signal": kind, "location": location}

    def _build_i3c_tab(self, notebook: ProtocolTabSwitcher) -> None:
        """Independent I3C page; it shares the MSO64 transport, not I2C logic."""
        page = ttk.Frame(notebook.pages, padding=14, style="App.TFrame")
        notebook.add(page, text="I3C")
        page.columnconfigure(1, weight=1); page.columnconfigure(5, weight=1)
        header = ttk.Frame(page, padding=(14, 12), style="Header.TFrame")
        header.grid(row=0, column=0, columnspan=6, sticky="ew", pady=(0, 14)); header.columnconfigure(0, weight=1)
        ttk.Label(header, text="I3C Electrical Timing", style="Header.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="MSO64 capture • SDR decode • I3C v1.2 Table 49/50 report", style="HeaderSub.TLabel").grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.i3c_address_var = tk.StringVar(value=self.address_var.get())
        self.i3c_output_var = tk.StringVar(value=str(Path.cwd() / "i3c_results"))
        self.i3c_address_label = ttk.Label(page, text="VISA address:")
        self.i3c_address_label.grid(row=1, column=0, sticky="w")
        ttk.Entry(page, textvariable=self.i3c_address_var, width=42).grid(row=1, column=1, sticky="ew")
        self.i3c_connect_button = ttk.Button(page, text="Connect", command=self.connect_i3c_scope, style="Secondary.TButton")
        self.i3c_connect_button.grid(row=1, column=2, padx=(8, 0))
        ttk.Label(page, text="Output folder:").grid(row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(page, textvariable=self.i3c_output_var).grid(row=2, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(page, text="Browse…", command=self.choose_i3c_output, style="Secondary.TButton").grid(row=2, column=3, padx=(8, 0), pady=(10, 0))
        ttk.Button(page, text="Custom specs…", command=self.edit_i3c_custom_specs, style="Secondary.TButton").grid(row=2, column=4, padx=(8, 0), pady=(10, 0))
        ttk.Button(page, text="Waveform viewer…", command=lambda: self.open_waveform_viewer("I3C"), style="Secondary.TButton").grid(row=2, column=5, padx=(8, 0), pady=(10, 0))
        ttk.Label(page, text="I3C capture map", style="Section.TLabel").grid(row=3, column=0, sticky="w", pady=(20, 2))
        ttk.Label(page, text="Select Controller SCL and SDA for SDR decode; Target is accepted as Slave.").grid(row=3, column=1, columnspan=5, sticky="e", pady=(20, 2))
        labels = ("Include", "Report signal name", "Scope", "Line", "Driver", "Probe location")
        for item_col, label in enumerate(labels): ttk.Label(page, text=label, style="Section.TLabel").grid(row=4, column=item_col, sticky="w", padx=3)
        self.i3c_channel_rows: list[dict[str, object]] = []
        defaults = (("Controller_SCL", "CH1", "SCL", "Controller"), ("Controller_SDA", "CH2", "SDA", "Controller"),
                    ("Target_SCL", "CH3", "SCL", "Target"), ("Target_SDA", "CH4", "SDA", "Target"))
        for item_row, (label, source, line, driver) in enumerate(defaults, start=5):
            self.i3c_channel_rows.append(self._i3c_channel_row(page, item_row, label, source, line, driver))
        self.i3c_run_button = ttk.Button(page, text="Measure captured I3C frame", command=self.run_i3c_measurement,
                                         state="disabled", style="Primary.TButton")
        self.i3c_run_button.grid(row=9, column=0, pady=(20, 0), sticky="w")
        self.i3c_status_var = tk.StringVar(value="Connect to the MSO64, then measure a captured I3C SDR frame.")
        ttk.Label(page, textvariable=self.i3c_status_var, style="Status.TLabel", wraplength=1050).grid(row=10, column=0, columnspan=6, sticky="ew", pady=(12, 0))

    def _i3c_channel_row(self, page: ttk.Frame, row: int, label: str, source: str, line: str, driver: str) -> dict[str, object]:
        use, name, scope = tk.BooleanVar(value=True), tk.StringVar(value=label), tk.StringVar(value=source)
        which_line, which_driver = tk.StringVar(value=line), tk.StringVar(value=driver)
        location = tk.StringVar(value=label)
        ttk.Checkbutton(page, text="Use", variable=use, style="Use.TCheckbutton").grid(row=row, column=0, padx=(0, 4))
        ttk.Entry(page, textvariable=name, width=23).grid(row=row, column=1, sticky="ew", padx=3)
        ttk.Combobox(page, textvariable=scope, values=["CH1", "CH2", "CH3", "CH4"], width=6, state="readonly").grid(row=row, column=2, padx=3)
        ttk.Combobox(page, textvariable=which_line, values=["SCL", "SDA"], width=7, state="readonly").grid(row=row, column=3, padx=3)
        ttk.Combobox(page, textvariable=which_driver, values=["Controller", "Target", "Bus"], width=10, state="readonly").grid(row=row, column=4, padx=3)
        ttk.Entry(page, textvariable=location, width=25).grid(row=row, column=5, sticky="ew", padx=3)
        return {"use": use, "name": name, "scope": scope, "line": which_line, "driver": which_driver,
                "location": location}

    def _channel_row(self, root: ttk.Frame, row: int, label: str, source: str, line: str, driver: str) -> dict[str, object]:
        use, name, scope, which_line, which_driver, location = (tk.BooleanVar(value=driver == "Master"), tk.StringVar(value=label),
            tk.StringVar(value=source), tk.StringVar(value=line), tk.StringVar(value=driver), tk.StringVar(value=label))
        ttk.Checkbutton(root, text="Use", variable=use, style="Use.TCheckbutton").grid(row=row, column=0, padx=(0, 4))
        ttk.Entry(root, textvariable=name, width=23).grid(row=row, column=1, sticky="ew", padx=3)
        ttk.Combobox(root, textvariable=scope, values=["CH1", "CH2", "CH3", "CH4"], width=6, state="readonly").grid(row=row, column=2, padx=3)
        ttk.Combobox(root, textvariable=which_line, values=["SCL", "SDA"], width=7, state="readonly").grid(row=row, column=3, padx=3)
        ttk.Combobox(root, textvariable=which_driver, values=["Master", "Slave", "Bus"], width=9, state="readonly").grid(row=row, column=4, padx=3)
        ttk.Entry(root, textvariable=location, width=34).grid(row=row, column=5, sticky="ew", padx=3)
        return {"use": use, "name": name, "scope": scope, "line": which_line, "driver": which_driver, "location": location}

    def choose_output(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.output_var.get())
        if chosen:
            self.output_var.set(chosen)

    def open_waveform_viewer(self, protocol: str, show_error: bool = True, *, autoload: bool = True) -> None:
        if protocol != "I2C" and isinstance(self.scope, TekMSO64) and (
                self._i2c_cancel is not None or self.scope.capture_id is not None or self._export_in_progress):
            return
        if self.scope is None:
            if show_error:
                messagebox.showerror("Waveform viewer", "Connect or load waveform data first.")
            return
        rows = {"I2C": self.channel_rows, "I3C": self.i3c_channel_rows, "SPI": self.spi_channel_rows,
                "QSPI": self.qspi_channel_rows, "JTAG": self.jtag_channel_rows, "UART": self.uart_channel_rows, "VGA": self.vga_channel_rows,
                "SGPIO": self.sgpio_channel_rows, "PESTI": self.pesti_channel_rows}[protocol]
        mapping: dict[str, str] = {}
        for row in rows:
            if not row["use"].get():
                continue
            source = row["scope"].get().strip()
            name_var = row.get("line") or row.get("signal") or row.get("endpoint")
            if source and name_var:
                role_var = row.get("driver") or row.get("direction")
                role = role_var.get().strip() if role_var else ""
                mapping[source] = f"{role} {name_var.get().strip()}".strip()
        if self.embedded_viewer is not None and self.embedded_viewer.winfo_exists():
            self.embedded_viewer.destroy()
        else:
            for child in self.viewer_host.winfo_children():
                child.destroy()
        protocol_specs = {
            "I2C": self.custom_specs, "I3C": self.i3c_custom_specs,
            "SPI": self.spi_custom_specs, "QSPI": self.qspi_custom_specs,
            "JTAG": self.jtag_custom_specs, "UART": self.uart_custom_specs,
            "VGA": self.vga_custom_specs, "SGPIO": self.sgpio_custom_specs,
            "PESTI": self.pesti_custom_specs,
        }[protocol]
        # A new connection must not surface a prior capture as if it were
        # current.  Only normal viewer opening after a completed measurement
        # may reuse precomputed data.
        precomputed = self.viewer_data.get(protocol) if autoload else None
        i2c_analysis = None
        if protocol == "I2C" and precomputed and self._i2c_runner:
            mapping = self._i2c_viewer_mapping or mapping
            i2c_analysis = self._i2c_runner.viewer_analysis
        self.embedded_viewer = WaveformViewer(self.viewer_host, self.scope, protocol, mapping,
                                               precomputed, protocol_specs,
                                               autoload=autoload, i2c_analysis=i2c_analysis)
        self.embedded_viewer.pack(fill="both", expand=True)
        self.after_idle(self._show_embedded_viewer)

    def _show_embedded_viewer(self) -> None:
        """Viewer is a fixed, flat bottom panel; no split-pane resize is used."""
        self.viewer_host.update_idletasks()

    def choose_i3c_output(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.i3c_output_var.get())
        if chosen:
            self.i3c_output_var.set(chosen)

    def choose_spi_output(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.spi_output_var.get())
        if chosen: self.spi_output_var.set(chosen)

    def choose_qspi_output(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.qspi_output_var.get())
        if chosen: self.qspi_output_var.set(chosen)
    def choose_jtag_output(self)->None:
        chosen=filedialog.askdirectory(initialdir=self.jtag_output_var.get())
        if chosen:self.jtag_output_var.set(chosen)
    def choose_uart_output(self)->None:
        chosen=filedialog.askdirectory(initialdir=self.uart_output_var.get())
        if chosen:self.uart_output_var.set(chosen)
    def choose_vga_output(self)->None:
        chosen=filedialog.askdirectory(initialdir=self.vga_output_var.get())
        if chosen:self.vga_output_var.set(chosen)
    def choose_sgpio_output(self)->None:
        chosen=filedialog.askdirectory(initialdir=self.sgpio_output_var.get())
        if chosen:self.sgpio_output_var.set(chosen)
    def choose_pesti_output(self)->None:
        chosen=filedialog.askdirectory(initialdir=self.pesti_output_var.get())
        if chosen:self.pesti_output_var.set(chosen)

    def edit_custom_specs(self) -> None:
        CustomSpecDialog(self, status_variable=self.status_var)

    def edit_i3c_custom_specs(self) -> None:
        CustomSpecDialog(self, fields=I3C_CUSTOM_SPEC_FIELDS, operators=I3C_CUSTOM_SPEC_OPERATORS,
                         drivers=("Controller", "Target"), attribute="i3c_custom_specs",
                         status_variable=self.i3c_status_var, protocol_name="I3C")

    def edit_spi_custom_specs(self) -> None:
        CustomSpecDialog(self, fields=SPI_CUSTOM_SPEC_FIELDS, operators=SPI_CUSTOM_SPEC_OPERATORS,
                         drivers=("Write", "Read"), attribute="spi_custom_specs",
                         status_variable=self.spi_status_var, protocol_name="SPI")

    def edit_qspi_custom_specs(self) -> None:
        CustomSpecDialog(self, fields=SPI_CUSTOM_SPEC_FIELDS, operators=SPI_CUSTOM_SPEC_OPERATORS, drivers=("Write", "Read"), attribute="qspi_custom_specs", status_variable=self.qspi_status_var, protocol_name="QSPI")
    def edit_jtag_custom_specs(self)->None:
        CustomSpecDialog(self,fields=JTAG_CUSTOM_SPEC_FIELDS,operators=JTAG_CUSTOM_SPEC_OPERATORS,drivers=("Write","Read"),attribute="jtag_custom_specs",status_variable=self.jtag_status_var,protocol_name="JTAG")
    def edit_uart_custom_specs(self)->None:
        CustomSpecDialog(self,fields=UART_CUSTOM_SPEC_FIELDS,operators=UART_CUSTOM_SPEC_OPERATORS,drivers=("TX","RX"),attribute="uart_custom_specs",status_variable=self.uart_status_var,protocol_name="UART")
    def edit_vga_custom_specs(self)->None:
        CustomSpecDialog(self,fields=VGA_CUSTOM_SPEC_FIELDS,operators=VGA_CUSTOM_SPEC_OPERATORS,drivers=("RGB","Sync"),attribute="vga_custom_specs",status_variable=self.vga_status_var,protocol_name="VGA")
    def edit_sgpio_custom_specs(self)->None:
        CustomSpecDialog(self, fields=SGPIO_CUSTOM_SPEC_FIELDS, operators=SGPIO_CUSTOM_SPEC_OPERATORS,
                         drivers=("Master", "Slave"), attribute="sgpio_custom_specs",
                         status_variable=self.sgpio_status_var, protocol_name="SGPIO")
    def edit_pesti_custom_specs(self)->None:
        CustomSpecDialog(self, fields=PESTI_CUSTOM_SPEC_FIELDS, operators=PESTI_CUSTOM_SPEC_OPERATORS,
                         drivers=("Initiator", "Target"), attribute="pesti_custom_specs",
                         status_variable=self.pesti_status_var, protocol_name="PESTI")

    def connect_scope(self) -> None:
        self._connect_source(self.address_var, "I2C")

    def _connect_source(self, address_var: tk.StringVar, protocol: str) -> None:
        """Connect the shared analysis pipeline to VISA or saved local arrays."""
        if self._connect_in_progress or self._i2c_cancel is not None or self._other_runs or self._export_in_progress:
            self.status_var.set("Finish or stop the current measurement before changing source.")
            return
        status_variables = {
            "I2C": self.status_var, "I3C": self.i3c_status_var, "SPI": self.spi_status_var,
            "QSPI": self.qspi_status_var, "JTAG": self.jtag_status_var, "UART": self.uart_status_var,
            "VGA": self.vga_status_var, "SGPIO": self.sgpio_status_var, "PESTI": self.pesti_status_var,
        }
        connect_buttons = {
            "I2C": self.connect_button, "I3C": self.i3c_connect_button, "SPI": self.spi_connect_button,
            "QSPI": self.qspi_connect_button, "JTAG": self.jtag_connect_button, "UART": self.uart_connect_button,
            "VGA": self.vga_connect_button, "SGPIO": self.sgpio_connect_button, "PESTI": self.pesti_connect_button,
        }
        status_target = status_variables[protocol]
        connect_button = connect_buttons[protocol]
        local = self.source_mode_var.get() == "local"
        # VISA Connect is a toggle.  It deliberately disconnects only; it
        # never transfers a record.  Local folders retain their explicit
        # "Load local data" action.
        if not local and self.scope is not None:
            self._disconnect_source()
            connect_button.configure(state="normal", text="Connect")
            state = "Disconnected from scope. Press Connect to establish a new VISA session."
            status_target.set(state)
            if protocol != "I2C":
                self.status_var.set(state)
            return
        saved_button_text = str(connect_button.cget("text"))
        destination = address_var.get().strip()
        status_target.set(f"{'Loading local waveform data' if self.source_mode_var.get() == 'local' else 'Connecting to scope'}: {destination}…")
        if protocol != "I2C":
            self.status_var.set(status_target.get())
        connect_button.configure(state="disabled", text="Connecting…")
        self._disconnect_source()
        self._connect_in_progress = True

        def connect() -> None:
            try:
                path = Path(destination).expanduser()
                if local:
                    source = I2CReplaySource(path) if path.suffix.lower() == ".json" and path.is_file() else LocalWaveformSource(path)
                else:
                    source = TekMSO64(destination)
                identity = source.connect()
                labels = source.read_channel_labels() if isinstance(source, TekMSO64) else {}
                self.events.put(("source_connected", (protocol, local, connect_button, status_target,
                                                       source, identity, labels)))
            except Exception as error:
                self.events.put(("source_error", (connect_button, status_target, saved_button_text, str(error))))

        threading.Thread(target=connect, daemon=True).start()

    def _finish_source_connection(self, protocol, local, connect_button, status_target,
                                  source, identity, labels) -> None:
        self._connect_in_progress = False
        connect_button.configure(state="normal", text=("Load local data" if local else "Disconnect"))
        self.scope = source
        if isinstance(source, I2CReplaySource):
            self._set_i2c_timing_profile(source.profile)
        self._refresh_script_runner_scope_state()
        self._update_channel_choices(source.available_channels())
        mapping = source.mapping if isinstance(source, I2CReplaySource) else (
            source.signal_mapping if isinstance(source, LocalWaveformSource) and protocol == "I2C" else {})
        if mapping.keys() >= {"SCL", "SDA"}:
            for row in self.channel_rows:
                enabled = row["driver"].get() == "Master"
                row["use"].set(enabled)
                if enabled:
                    row["scope"].set(mapping[row["line"].get()])
        self.run_button.configure(text="Measure I2C capture" if local else "Arm I2C capture")
        if self._visa_export_button is not None:
            self._visa_export_button.configure(state="normal" if not local else "disabled")
        label_count = self._apply_scope_signal_names(protocol, labels) if labels else 0
        if local:
            state = f"Loaded: {identity}"
        else:
            backend = getattr(source, "backend_name", "")
            state = f"Connected: {identity}" + (f" [{backend}]" if backend else "")
            if label_count:
                state += f" • imported {label_count} scope signal name(s)"
        status_target.set(state)
        if protocol != "I2C":
            self.status_var.set(state)
        for button_name in ("run_button", "i3c_run_button", "spi_run_button", "qspi_run_button",
                            "jtag_run_button", "uart_run_button", "vga_run_button", "sgpio_run_button",
                            "pesti_run_button"):
            getattr(self, button_name).configure(state="normal")
        # Connection imports only inexpensive scope metadata (e.g. labels).
        # It must never initiate a CURVE? download; the embedded panel starts
        # in a deliberate idle state with its Load waveform button.
        self.open_waveform_viewer(protocol, show_error=False, autoload=False)

    def _update_channel_choices(self, channels: list[str]) -> None:
        def update(parent) -> None:
            for child in parent.winfo_children():
                if isinstance(child, ttk.Combobox):
                    values = child.cget("values")
                    if values and all(re.fullmatch(r"CH[1-8]", str(value)) for value in values):
                        child.configure(values=channels)
                update(child)
        update(self)

    def _apply_scope_signal_names(self, protocol: str, labels: dict[str, str]) -> int:
        """Copy MSO64 trace labels into enabled rows of the connected tab."""
        rows_by_protocol = {
            "I2C": self.channel_rows,
            "I3C": self.i3c_channel_rows,
            "SPI": self.spi_channel_rows,
            "QSPI": self.qspi_channel_rows,
            "JTAG": self.jtag_channel_rows,
            "UART": self.uart_channel_rows,
            "VGA": self.vga_channel_rows,
            "SGPIO": self.sgpio_channel_rows,
            "PESTI": self.pesti_channel_rows,
        }
        updated = 0
        for row in rows_by_protocol.get(protocol, ()):
            if not row["use"].get():
                continue
            source = row["scope"].get().strip().upper()
            label = labels.get(source, "").strip()
            if label:
                row["name"].set(label)
                updated += 1
        return updated

    def connect_i3c_scope(self) -> None:
        self._connect_source(self.i3c_address_var, "I3C")

    def connect_spi_scope(self) -> None:
        self._connect_source(self.spi_address_var, "SPI")

    def connect_qspi_scope(self) -> None:
        self._connect_source(self.qspi_address_var, "QSPI")
    def connect_jtag_scope(self)->None:
        self._connect_source(self.jtag_address_var, "JTAG")
    def connect_uart_scope(self)->None:
        self._connect_source(self.uart_address_var, "UART")
    def connect_vga_scope(self)->None:
        self._connect_source(self.vga_address_var, "VGA")
    def connect_sgpio_scope(self)->None:
        self._connect_source(self.sgpio_address_var, "SGPIO")
    def connect_pesti_scope(self)->None:
        self._connect_source(self.pesti_address_var, "PESTI")

    def _collect_channels(self) -> list[ChannelConfig]:
        result: list[ChannelConfig] = []
        for item in self.channel_rows:
            if not item["use"].get():
                continue
            fields = {key: item[key].get().strip() for key in ("name", "scope", "line", "driver", "location")}
            if not all(fields[key] for key in ("name", "scope", "line", "driver")):
                raise ValueError("Every enabled row requires report name, scope channel, line, and driver.")
            # Probe location is a report annotation, not a signal-analysis
            # prerequisite. Keep the report traceable even when it is omitted.
            if not fields["location"]:
                fields["location"] = fields["name"]
            result.append(ChannelConfig(True, fields["name"], fields["scope"], fields["line"], fields["driver"], fields["location"]))
        if not result:
            raise ValueError("Enable at least one probe row.")
        MeasurementRunner._master_decode_sources(result)
        sources = [channel.source for channel in result]
        if len(sources) != len(set(sources)):
            raise ValueError("Each enabled I2C probe must have a distinct channel.")
        if isinstance(self.scope, TekMSO64):
            missing = [f"{channel.label} → {channel.source}" for channel in result
                       if channel.source not in self.scope.physical_channels]
            if missing:
                raise ValueError("Reassign unavailable scope channels: " + ", ".join(missing))
        clock_sides = {channel.driver.casefold() for channel in result if channel.line.upper() == "SCL"}
        missing_clock_sides = sorted({channel.driver for channel in result
                                      if channel.line.upper() == "SDA"
                                      and channel.driver.casefold() not in clock_sides})
        if missing_clock_sides:
            raise ValueError("Each enabled SDA probe needs an enabled SCL probe on the same side: "
                             + ", ".join(missing_clock_sides))
        return result

    def _collect_i3c_channels(self) -> list[I3CChannelConfig]:
        result: list[I3CChannelConfig] = []
        for item in self.i3c_channel_rows:
            if not item["use"].get():
                continue
            fields = {key: item[key].get().strip() for key in ("name", "scope", "line", "driver", "location")}
            if not all(fields[key] for key in ("name", "scope", "line", "driver")):
                raise ValueError("Every enabled I3C row requires signal name, scope channel, line, and driver.")
            result.append(I3CChannelConfig(True, fields["name"], fields["scope"], fields["line"], fields["driver"],
                                           fields["location"] or fields["name"]))
        if not result:
            raise ValueError("Enable at least one I3C probe row.")
        I3CMeasurementRunner._decode_sources(result)
        return result

    def _collect_spi_channels(self) -> list[SPIChannelConfig]:
        result: list[SPIChannelConfig] = []
        for item in self.spi_channel_rows:
            if not item["use"].get(): continue
            values = {key: item[key].get().strip() for key in ("name", "scope", "signal", "location")}
            if not all(values[key] for key in ("name", "scope", "signal")): raise ValueError("Each enabled SPI row needs a name, scope and signal.")
            result.append(SPIChannelConfig(True, values["name"], values["scope"], values["signal"], values["location"] or values["name"]))
        signals = [channel.signal for channel in result]
        if len(signals) != len(set(signals)) or not {"CLK", "CS", "MOSI"} <= set(signals): raise ValueError("Assign one each of CLK, CS and MOSI; MISO is optional.")
        return result

    def _collect_qspi_channels(self) -> list[QSPIChannelConfig]:
        result=[]
        for item in self.qspi_channel_rows:
            if not item["use"].get(): continue
            data={key:item[key].get().strip() for key in ("name","scope","signal","direction","location")}
            result.append(QSPIChannelConfig(True,data["name"],data["scope"],data["signal"],data["location"] or data["name"],data["direction"]))
        signals=[item.signal for item in result]
        if len(signals)!=len(set(signals)) or not {"CLK","CS","IO0"} <= set(signals): raise ValueError("Assign one CLK, CS and IO0. Enable IO1–IO3 only when those lanes are captured.")
        return result
    def _collect_jtag_channels(self)->list[JTAGChannelConfig]:
        result=[]
        for item in self.jtag_channel_rows:
            if item["use"].get():
                d={k:item[k].get().strip() for k in ("name","scope","signal","direction","location")};result.append(JTAGChannelConfig(True,d["name"],d["scope"],d["signal"],d["location"] or d["name"],d["direction"]))
        if not {"TCK","TMS","TDI"}<={x.signal for x in result}:raise ValueError("JTAG requires TCK, TMS and TDI.")
        return result
    def _collect_uart_channels(self)->list[UARTChannelConfig]:
        result=[]
        for item in self.uart_channel_rows:
            if item["use"].get():
                d={k:item[k].get().strip() for k in ("name","scope","direction","level","location")};result.append(UARTChannelConfig(True,d["name"],d["scope"],d["direction"],d["location"] or d["name"],d["level"]))
        if not result:raise ValueError("Enable at least one UART channel.")
        return result
    def _collect_vga_channels(self)->list[VGAChannelConfig]:
        result=[]
        for item in self.vga_channel_rows:
            if item["use"].get():
                d={k:item[k].get().strip() for k in ("name","scope","signal","location")};result.append(VGAChannelConfig(True,d["name"],d["scope"],d["signal"],d["location"] or d["name"]))
        return result
    def _collect_sgpio_channels(self)->list[SGPIOChannelConfig]:
        result=[]
        for item in self.sgpio_channel_rows:
            if not item["use"].get(): continue
            fields={key:item[key].get().strip() for key in ("name","scope","signal","driver","location")}
            if not all(fields[key] for key in ("name","scope","signal","driver")):
                raise ValueError("Each enabled SGPIO row requires signal name, scope, signal type and driver.")
            result.append(SGPIOChannelConfig(True,fields["name"],fields["scope"],fields["signal"],fields["driver"],fields["location"] or fields["name"]))
        if not result:
            raise ValueError("Enable at least one SGPIO signal.")
        side_signals = [(channel.driver, channel.signal) for channel in result]
        if len(side_signals) != len(set(side_signals)):
            raise ValueError("Assign each SGPIO signal type only once per side.")
        sides = {channel.driver for channel in result}
        missing_clocks = [side for side in sides if (side, "SCLK") not in side_signals]
        if missing_clocks:
            raise ValueError("Each enabled SGPIO side requires its own SCLK channel: " + ", ".join(missing_clocks))
        return result
    def _collect_pesti_channels(self)->list[PESTIChannelConfig]:
        result=[]
        for item in self.pesti_channel_rows:
            if not item["use"].get(): continue
            data={key:item[key].get().strip() for key in ("name","scope","endpoint","location")}
            if not all(data[key] for key in ("name","scope","endpoint")): raise ValueError("Each enabled PESTI row needs signal name, scope and endpoint.")
            result.append(PESTIChannelConfig(True,data["name"],data["scope"],data["endpoint"],data["location"] or data["name"]))
        endpoints=[channel.endpoint for channel in result]
        if not result: raise ValueError("Enable at least one PESTI waveform.")
        if len(endpoints)!=len(set(endpoints)): raise ValueError("Assign one captured waveform to each PESTI endpoint.")
        return result

    def open_i2c_replay(self) -> None:
        if self._connect_in_progress or self._i2c_cancel is not None or self._other_runs or self._export_in_progress:
            self.status_var.set("Finish or stop the current operation before opening a replay.")
            return
        name = filedialog.askopenfilename(title="Open I2C handoff", filetypes=[("I2C handoff", "*.json")])
        if name:
            self.source_mode_var.set("local")
            self._source_mode_changed()
            self.address_var.set(name)
            self._connect_source(self.address_var, "I2C")

    def load_i2c_profile(self) -> None:
        chosen = filedialog.askopenfilename(title="Load I2C device profile", filetypes=[("JSON profiles", "*.json")])
        if not chosen:
            return
        try:
            document = json.loads(Path(chosen).read_text(encoding="utf-8"))
            profile = I2CProfile.from_dict(document["profile"] if "profile" in document else document)
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror("Invalid I2C profile", str(error))
            return
        if messagebox.askokcancel("Confirm I2C profile",
                                  f"Use {profile.profile_id} r{profile.revision} for {profile.device} "
                                  f"at {profile.frequency_hz:g} Hz?"):
            self.i2c_profile = profile
            self._set_i2c_timing_profile(profile)
            self.status_var.set(f"Selected I2C profile: {profile.profile_id} r{profile.revision}.")

    def _set_i2c_timing_profile(self, profile: I2CProfile) -> None:
        self._i2c_timing_overrides.clear()
        uncertainty = profile.timing_uncertainty
        self.i2c_timing_mode.set(uncertainty.mode.capitalize() if uncertainty else "Auto")

    def _i2c_timing_config(self, profile: I2CProfile | None) -> TimingUncertainty | None:
        mode = self.i2c_timing_mode.get().lower()
        configured = self._i2c_timing_overrides.get(mode)
        if configured is None and profile and profile.timing_uncertainty and profile.timing_uncertainty.mode == mode:
            configured = profile.timing_uncertainty
        return configured or (TimingUncertainty(mode="auto") if mode == "auto" else None)

    def edit_i2c_timing(self) -> None:
        mode = self.i2c_timing_mode.get().lower()
        source = self.scope
        profile = source.profile if isinstance(source, I2CReplaySource) else self.i2c_profile
        configured = self._i2c_timing_config(profile)
        channel_names = []
        if mode == "manual":
            try:
                channel_names = sorted({channel.source for channel in self._collect_channels()})
            except ValueError as error:
                messagebox.showerror("Probe map required", str(error))
                return
        window = tk.Toplevel(self)
        window.title(f"Timing uncertainty · {mode.capitalize()}")
        window.transient(self)
        window.grab_set()
        frame = ttk.Frame(window, padding=12)
        frame.pack(fill="both", expand=True)
        factor = tk.StringVar(window, value=f"{configured.warning_factor if configured else 1:g}")
        skew = tk.StringVar(window, value=f"{configured.residual_skew_s * 1e9 if configured else 0:g}")
        for row, (label, variable) in enumerate((("DTA warning factor", factor), ("Residual skew (ns)", skew))):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=3)
            ttk.Entry(frame, textvariable=variable, width=12).grid(row=row, column=1, sticky="w", pady=3)
        channel_entries = {}
        if mode == "manual":
            live_model = source.model_from_identity(source.identity) if isinstance(source, TekMSO64) else ""
            default_model = configured.model if configured else (live_model if live_model in TEK_DTA_MODELS else "MSO64B")
            model = tk.StringVar(window, value=default_model)
            ttk.Label(frame, text="Scope model").grid(row=2, column=0, sticky="w", pady=3)
            ttk.Combobox(frame, textvariable=model, values=tuple(TEK_DTA_MODELS), state="readonly",
                         width=11).grid(row=2, column=1, sticky="w", pady=3)
            for column, heading in enumerate(("Channel", "Input noise (mV RMS)", "Bandwidth (MHz)",
                                               "Input scale (mV/div)", "Probe attenuation (×)")):
                ttk.Label(frame, text=heading).grid(row=3, column=column, sticky="w", padx=4, pady=(10, 3))
            for row, name in enumerate(channel_names, start=4):
                channel = configured.channels.get(name) if configured else None
                defaults = (channel.input_noise_rms_v * 1000, channel.bandwidth_hz / 1e6,
                            channel.volts_per_div * 1000, channel.probe_attenuation) if channel else (None, None, None, 1)
                ttk.Label(frame, text=name).grid(row=row, column=0, sticky="w", padx=4, pady=3)
                entries = [tk.StringVar(window, value=f"{value:g}" if value is not None else "") for value in defaults]
                channel_entries[name] = entries
                for column, variable in enumerate(entries, start=1):
                    ttk.Entry(frame, textvariable=variable, width=12).grid(row=row, column=column, sticky="w", padx=4, pady=3)

        def save() -> None:
            try:
                settings = dict(mode=mode, warning_factor=float(factor.get()), residual_skew_s=float(skew.get()) * 1e-9)
                if mode == "manual":
                    settings.update(model=model.get(), channels={})
                    for name, entries in channel_entries.items():
                        noise, bandwidth, scale, attenuation = (float(entry.get()) for entry in entries)
                        settings["channels"][name] = dict(input_noise_rms_v=noise / 1000, bandwidth_hz=bandwidth * 1e6,
                                                          volts_per_div=scale / 1000, probe_attenuation=attenuation)
                self._i2c_timing_overrides[mode] = TimingUncertainty.from_dict(settings)
            except ValueError as error:
                messagebox.showerror("Invalid timing settings", str(error), parent=window)
                return
            window.destroy()

        ttk.Button(frame, text="Save", command=save).grid(row=4 + len(channel_names), column=0, sticky="w", pady=(10, 0))
        ttk.Button(frame, text="Cancel", command=window.destroy).grid(row=4 + len(channel_names), column=1,
                                                                      sticky="w", pady=(10, 0))

    def run_measurement(self) -> None:
        source = self.scope
        if source is None:
            messagebox.showerror("Not connected", "Connect the scope or choose an I2C replay first.")
            return
        if self._i2c_cancel is not None or self._export_in_progress or self._other_runs:
            return
        if self.script_runner is not None and self.script_runner._running:
            self.status_var.set("Wait for the active script to finish before measuring.")
            return
        if self.embedded_viewer is not None and self.embedded_viewer._load_in_progress:
            self.status_var.set("Wait for the waveform viewer to finish loading.")
            return
        try:
            channels = self._collect_channels()
        except ValueError as error:
            messagebox.showerror("Probe map required", str(error))
            return
        profile = source.profile if isinstance(source, I2CReplaySource) else self.i2c_profile
        uncertainty = self._i2c_timing_config(profile)
        if uncertainty is None:
            messagebox.showerror("Timing settings required", "Enter Manual values in Timing settings… or select Auto.")
            return
        output = Path(self.output_var.get())
        cancel = self._i2c_cancel = threading.Event()
        self._i2c_command_ready = threading.Event()
        self._i2c_transcript = []
        self.run_button.configure(state="disabled")
        self.i2c_profile_button.configure(state="disabled")
        self.i2c_timing_selector.configure(state="disabled")
        self.i2c_timing_button.configure(state="disabled")
        self.i2c_stop_button.configure(state="normal")
        active_manual = isinstance(source, TekMSO64) and source.capture_id is None
        self.status_var.set("Preparing I2C capture…" if active_manual else "Reading I2C capture…")
        if active_manual:
            self.open_bmc_console()
        runner = MeasurementRunner(source, output, lambda message: self.events.put(("i2c_run_status", (cancel, message))),
                                   self.custom_specs, save_manifest=self.i2c_save_manifest.get(), timing_uncertainty=uncertainty)
        threading.Thread(target=self._worker, args=(runner, channels, profile, cancel, self._i2c_command_ready,
                                                    self._i2c_transcript, active_manual), daemon=True).start()

    def stop_i2c_run(self) -> None:
        if self._i2c_cancel is not None:
            self._i2c_cancel.set()
            self._i2c_waiting_for_command = False
            self.status_var.set("Stopping I2C measurement…")

    def _before_board_command(self):
        if self._i2c_cancel is None:
            return True
        if self._i2c_waiting_for_command and not self._i2c_cancel.is_set():
            scope = self.scope
            token = self._i2c_cancel
            def verify() -> None:
                if token.is_set():
                    raise RuntimeError("Capture stopped before the board command was sent.")
                scope.verify_ready_for_board()
            return token, verify
        self.status_var.set("Board command unavailable until the scope shows Armed.")
        return False

    def _after_board_command(self, command: str, permission, error: Exception | None) -> None:
        if isinstance(permission, tuple) and permission[0] is self._i2c_cancel:
            self._i2c_waiting_for_command = False
            self._i2c_transcript.append({"kind": "command_error", "text": str(error)} if error
                                        else {"kind": "command_sent", "text": command})
            self._i2c_command_ready.set()

    def _record_board_output(self, text: str) -> None:
        if self._i2c_cancel is not None and self._i2c_command_ready.is_set():
            self._i2c_transcript.append({"kind": "board_output", "text": text})

    def export_i2c_run(self) -> None:
        runner = self._i2c_runner
        if runner is None or not hasattr(runner, "last_run"):
            return
        destination = runner.last_run[2]
        name = filedialog.asksaveasfilename(initialdir=destination.parent, initialfile=destination.name,
                                            defaultextension=".xlsx", filetypes=[("Excel workbook", "*.xlsx")])
        if not name:
            return
        self.i2c_retry_button.configure(state="disabled")
        def worker() -> None:
            try:
                runner.export_report(Path(name))
                self.events.put(("i2c_retry", f"Exported: {name}"))
            except (OSError, ValueError) as error:
                self.events.put(("i2c_retry", f"Excel export failed: {error}"))
        threading.Thread(target=worker, daemon=True).start()

    def _can_start_other_run(self) -> bool:
        if self._i2c_cancel is not None or self._export_in_progress or self._other_runs or (
                isinstance(self.scope, TekMSO64) and self.scope.capture_id is not None):
            self.status_var.set("Finish the current capture or export first.")
            return False
        return True

    def run_i3c_measurement(self) -> None:
        if not self._can_start_other_run():
            return
        if self.scope is None:
            messagebox.showerror("Not connected", "Connect to the MSO64 first."); return
        try:
            channels = self._collect_i3c_channels()
        except ValueError as error:
            messagebox.showerror("I3C probe map required", str(error)); return
        self.i3c_run_button.configure(state="disabled")
        self.i3c_status_var.set("Starting I3C measurement… do not change the captured acquisition.")
        self._start_other_run(self._i3c_worker, channels)

    def run_spi_measurement(self) -> None:
        if not self._can_start_other_run():
            return
        if self.scope is None: messagebox.showerror("Not connected", "Connect to the MSO64 first."); return
        try: channels = self._collect_spi_channels()
        except ValueError as error: messagebox.showerror("SPI probe map required", str(error)); return
        self.spi_run_button.configure(state="disabled"); self.spi_status_var.set("Starting SPI measurement…")
        self._start_other_run(self._spi_worker, channels)

    def run_qspi_measurement(self) -> None:
        if not self._can_start_other_run():
            return
        if self.scope is None: messagebox.showerror("Not connected","Connect to the MSO64 first."); return
        try: channels=self._collect_qspi_channels()
        except ValueError as error: messagebox.showerror("QSPI probe map required",str(error)); return
        self.qspi_run_button.configure(state="disabled"); self.qspi_status_var.set("Starting QSPI measurement…"); self._start_other_run(self._qspi_worker, channels)
    def run_jtag_measurement(self)->None:
        if not self._can_start_other_run():
            return
        if self.scope is None:messagebox.showerror("Not connected","Connect to the MSO64 first.");return
        try:channels=self._collect_jtag_channels()
        except ValueError as error:messagebox.showerror("JTAG probe map required",str(error));return
        self.jtag_run_button.configure(state="disabled");self._start_other_run(self._jtag_worker, channels)
    def run_uart_measurement(self)->None:
        if not self._can_start_other_run():
            return
        if self.scope is None:messagebox.showerror("Not connected","Connect or load data first.");return
        try:channels=self._collect_uart_channels()
        except ValueError as error:messagebox.showerror("UART mapping required",str(error));return
        self.uart_run_button.configure(state="disabled");self._start_other_run(self._uart_worker, channels)
    def run_vga_measurement(self)->None:
        if not self._can_start_other_run():
            return
        if self.scope is None:messagebox.showerror("Not connected","Connect or load data first.");return
        channels=self._collect_vga_channels();self.vga_run_button.configure(state="disabled");self._start_other_run(self._vga_worker, channels)
    def run_sgpio_measurement(self)->None:
        if not self._can_start_other_run():
            return
        if self.scope is None:messagebox.showerror("Not connected","Connect or load data first.");return
        try:channels=self._collect_sgpio_channels()
        except ValueError as error:messagebox.showerror("SGPIO mapping required",str(error));return
        self.sgpio_run_button.configure(state="disabled");self.sgpio_status_var.set("Starting SGPIO measurement...");self._start_other_run(self._sgpio_worker, channels)
    def run_pesti_measurement(self)->None:
        if not self._can_start_other_run():
            return
        if self.scope is None: messagebox.showerror("Not connected","Connect or load data first.");return
        try: channels=self._collect_pesti_channels()
        except ValueError as error: messagebox.showerror("PESTI mapping required",str(error));return
        self.pesti_run_button.configure(state="disabled");self.pesti_status_var.set("Starting PESTI measurement...");self._start_other_run(self._pesti_worker, channels)

    def _start_other_run(self, task, channels) -> None:
        self._other_runs += 1
        source = self.scope
        def worker() -> None:
            try:
                with source.io_lock if isinstance(source, TekMSO64) else nullcontext():
                    task(channels)
            finally:
                self.events.put(("other_run_finished", None))
        threading.Thread(target=worker, daemon=True).start()

    def _worker(self, runner: MeasurementRunner, channels: list[ChannelConfig], profile: I2CProfile | None,
                cancel: threading.Event, command_ready: threading.Event, transcript: list[dict[str, str]],
                active_manual: bool) -> None:
        source = runner.scope
        try:
            if active_manual:
                clock, _ = runner._master_decode_sources(channels)
                with source.io_lock:
                    settings = dict(profile.scope_settings) if profile else {}
                    if profile:
                        settings.setdefault("time_per_div_s", 4 / profile.frequency_hz)
                    source.prepare_i2c_capture(sorted({channel.source for channel in channels}), clock, settings)
                    if cancel.is_set():
                        raise TimeoutError("Capture stopped.")
                    source.arm_single_trigger(trigger_source=clock)
                self.events.put(("i2c_armed", cancel))
                deadline = time.monotonic() + 90
                while not cancel.is_set() and not command_ready.wait(.1):
                    if time.monotonic() >= deadline:
                        raise TimeoutError("No board command sent while the scope was Armed.")
                if cancel.is_set():
                    raise TimeoutError("Capture stopped.")
                failure = next((event["text"] for event in transcript if event["kind"] == "command_error"), None)
                if failure:
                    raise RuntimeError(f"Board command could not be sent: {failure}")
            report = runner.run(channels, profile=profile, cancel=cancel, transcript=transcript)
            self.events.put(("i2c_finished", (cancel, runner, report, None)))
        except Exception as error:
            if active_manual and source.capture_id is not None:
                try:
                    source.stop_pending_capture()
                except Exception:
                    LOG.warning("Could not stop pending acquisition.", exc_info=True)
            if active_manual and not hasattr(runner, "viewer_analysis"):
                try:
                    runner.run(channels, profile=profile, cancel=cancel, transcript=transcript, capture_error=error)
                except Exception:
                    LOG.warning("Could not save failed capture evidence.", exc_info=True)
            LOG.exception("I2C measurement failed")
            self.events.put(("i2c_finished", (cancel, runner, None, error)))

    def _i3c_worker(self, channels: list[I3CChannelConfig]) -> None:
        try:
            runner = I3CMeasurementRunner(self.scope, Path(self.i3c_output_var.get()),
                                          lambda text: self.events.put(("i3c_status", text)), self.i3c_custom_specs)
            report = runner.run(channels); self.viewer_data["I3C"] = (runner.viewer_waveforms, runner.viewer_values); self.events.put(("i3c_done", report))
        except Exception as error:
            LOG.exception("I3C measurement failed")
            self.events.put(("i3c_error", error))

    def _spi_worker(self, channels: list[SPIChannelConfig]) -> None:
        try:
            runner = SPIMeasurementRunner(self.scope, Path(self.spi_output_var.get()), lambda text: self.events.put(("spi_status", text)), self.spi_custom_specs); report = runner.run(channels); self.viewer_data["SPI"] = (runner.viewer_waveforms, runner.viewer_values)
            self.events.put(("spi_done", report))
        except Exception as error:
            LOG.exception("SPI measurement failed"); self.events.put(("spi_error", error))

    def _qspi_worker(self, channels: list[QSPIChannelConfig]) -> None:
        try:
            runner=QSPIMeasurementRunner(self.scope,Path(self.qspi_output_var.get()),lambda text:self.events.put(("qspi_status",text)),self.qspi_custom_specs); report=runner.run(channels); self.viewer_data["QSPI"]=(runner.viewer_waveforms,runner.viewer_values); self.events.put(("qspi_done",report))
        except Exception as error: LOG.exception("QSPI measurement failed"); self.events.put(("qspi_error",error))
    def _jtag_worker(self,channels:list[JTAGChannelConfig])->None:
        try:
            runner=JTAGMeasurementRunner(self.scope,Path(self.jtag_output_var.get()),lambda text:self.events.put(("jtag_status",text)),self.jtag_custom_specs); report=runner.run(channels); self.viewer_data["JTAG"]=(runner.viewer_waveforms,runner.viewer_values); self.events.put(("jtag_done",report))
        except Exception as error:LOG.exception("JTAG measurement failed");self.events.put(("jtag_error",error))
    def _uart_worker(self,channels:list[UARTChannelConfig])->None:
        try:
            runner=UARTMeasurementRunner(self.scope,Path(self.uart_output_var.get()),lambda text:self.events.put(("uart_status",text)),self.uart_custom_specs);report=runner.run(channels);self.viewer_data["UART"]=(runner.viewer_waveforms,runner.viewer_values);self.events.put(("uart_done",report))
        except Exception as error:LOG.exception("UART measurement failed");self.events.put(("uart_error",error))
    def _vga_worker(self,channels:list[VGAChannelConfig])->None:
        try:
            runner=VGAMeasurementRunner(self.scope,Path(self.vga_output_var.get()),lambda text:self.events.put(("vga_status",text)),self.vga_custom_specs);report=runner.run(channels);self.viewer_data["VGA"]=(runner.viewer_waveforms,runner.viewer_values);self.events.put(("vga_done",report))
        except Exception as error:self.events.put(("vga_error",error))
    def _sgpio_worker(self,channels:list[SGPIOChannelConfig])->None:
        try:
            runner=SGPIOMeasurementRunner(self.scope,Path(self.sgpio_output_var.get()),lambda text:self.events.put(("sgpio_status",text)),self.sgpio_custom_specs)
            report=runner.run(channels);self.viewer_data["SGPIO"]=(runner.viewer_waveforms,runner.viewer_values);self.events.put(("sgpio_done",report))
        except Exception as error:
            LOG.exception("SGPIO measurement failed");self.events.put(("sgpio_error",error))
    def _pesti_worker(self,channels:list[PESTIChannelConfig])->None:
        try:
            runner=PESTIMeasurementRunner(self.scope,Path(self.pesti_output_var.get()),lambda text:self.events.put(("pesti_status",text)),self.pesti_custom_specs)
            report=runner.run(channels);self.viewer_data["PESTI"]=(runner.viewer_waveforms,runner.viewer_values);self.events.put(("pesti_done",report))
        except Exception as error:
            LOG.exception("PESTI measurement failed");self.events.put(("pesti_error",error))

    def _drain_events(self) -> None:
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "status": self.status_var.set(str(value))
                elif kind == "i3c_status": self.i3c_status_var.set(str(value))
                elif kind == "spi_status": self.spi_status_var.set(str(value))
                elif kind == "qspi_status": self.qspi_status_var.set(str(value))
                elif kind == "jtag_status":self.jtag_status_var.set(str(value))
                elif kind == "uart_status":self.uart_status_var.set(str(value))
                elif kind == "vga_status":self.vga_status_var.set(str(value))
                elif kind == "sgpio_status":self.sgpio_status_var.set(str(value))
                elif kind == "pesti_status":self.pesti_status_var.set(str(value))
                elif kind == "export_status":
                    self.status_var.set(str(value))
                elif kind == "export_done":
                    destination, summary = value
                    self._export_in_progress = False
                    if self._visa_export_button is not None and isinstance(self.scope, TekMSO64):
                        self._visa_export_button.configure(state="normal")
                    details = "\n".join(summary)
                    self.status_var.set(f"Exported local waveform data to: {destination}")
                    messagebox.showinfo("Local data exported",
                                        f"Saved to:\n{destination}\n\n{details}")
                elif kind == "export_error":
                    self._export_in_progress = False
                    if self._visa_export_button is not None and isinstance(self.scope, TekMSO64):
                        self._visa_export_button.configure(state="normal")
                    self.status_var.set(f"Local-data export failed: {value}")
                    messagebox.showerror("Local-data export failed", str(value))
                elif kind == "source_connected":
                    self._finish_source_connection(*value)
                elif kind == "source_error":
                    button, status, label, error = value
                    self._connect_in_progress = False
                    button.configure(state="normal", text=label)
                    status.set(f"Connection failed: {error}")
                    messagebox.showerror("Connection failed", error)
                elif kind == "i2c_run_status":
                    token, message = value
                    if token is self._i2c_cancel:
                        self.status_var.set(message)
                elif kind == "i2c_armed":
                    if value is self._i2c_cancel and not value.is_set():
                        self._i2c_waiting_for_command = True
                        message = "Armed. Send the board command from the console."
                        self.status_var.set(message)
                        if self.bmc_console is not None and self.bmc_console.winfo_exists():
                            self.bmc_console.status_var.set(message)
                elif kind == "i2c_script_armed":
                    if value is self.scope and self._i2c_cancel is None:
                        self.run_button.configure(text="Measure armed capture")
                elif kind == "i2c_finished":
                    token, runner, report, error = value
                    if token is not self._i2c_cancel:
                        continue
                    self._i2c_cancel = None
                    self._i2c_waiting_for_command = False
                    self.run_button.configure(state="normal", text="Arm I2C capture" if isinstance(self.scope, TekMSO64)
                                              else "Measure I2C capture")
                    self.i2c_stop_button.configure(state="disabled")
                    self.i2c_profile_button.configure(state="normal")
                    self.i2c_timing_selector.configure(state="readonly")
                    self.i2c_timing_button.configure(state="normal")
                    if hasattr(runner, "last_run"):
                        self._i2c_runner = runner
                        self._i2c_viewer_mapping = {probe["source"]: f"{probe['driver']} {probe['line']}"
                                                    for probe in runner.last_run[1]["mapping"]}
                        self.viewer_data["I2C"] = (runner.viewer_waveforms, runner.viewer_values)
                        self.i2c_retry_button.configure(state="normal")
                        self.open_waveform_viewer("I2C", show_error=False)
                    if error:
                        self.status_var.set(f"{'Stopped' if token.is_set() else 'Failed'}: {error}")
                    else:
                        run = runner.last_run[1]
                        count = run["near_limit_count"]
                        warnings = f" · Near limit ({count})" if count else ""
                        uncertainty = run["timing_uncertainty"]
                        if uncertainty and uncertainty["note"]:
                            warnings += " · DTA unavailable"
                        self.status_var.set(f"{run['state']} — {run['verdict']}{warnings}: {report}")
                elif kind == "i2c_retry":
                    self.i2c_retry_button.configure(state="normal")
                    self.status_var.set(str(value))
                elif kind == "other_run_finished":
                    self._other_runs = max(0, self._other_runs - 1)
                elif kind == "i3c_done":
                    self.i3c_status_var.set(f"Completed: {value}")
                    messagebox.showinfo("I3C completed", f"Report saved to:\n{value}")
                    self.i3c_run_button.configure(state="normal")
                elif kind == "i3c_error":
                    self.i3c_status_var.set(f"Failed: {value}")
                    messagebox.showerror("I3C measurement failed", str(value))
                    self.i3c_run_button.configure(state="normal")
                elif kind == "spi_done":
                    self.spi_status_var.set(f"Completed: {value}"); messagebox.showinfo("SPI completed", f"Report saved to:\n{value}"); self.spi_run_button.configure(state="normal")
                elif kind == "spi_error":
                    self.spi_status_var.set(f"Failed: {value}"); messagebox.showerror("SPI measurement failed", str(value)); self.spi_run_button.configure(state="normal")
                elif kind == "qspi_done":
                    self.qspi_status_var.set(f"Completed: {value}"); messagebox.showinfo("QSPI completed",f"Report saved to:\n{value}"); self.qspi_run_button.configure(state="normal")
                elif kind == "qspi_error":
                    self.qspi_status_var.set(f"Failed: {value}"); messagebox.showerror("QSPI measurement failed",str(value)); self.qspi_run_button.configure(state="normal")
                elif kind=="jtag_done":self.jtag_status_var.set(f"Completed: {value}");messagebox.showinfo("JTAG completed",f"Report saved to:\n{value}");self.jtag_run_button.configure(state="normal")
                elif kind=="jtag_error":self.jtag_status_var.set(f"Failed: {value}");messagebox.showerror("JTAG measurement failed",str(value));self.jtag_run_button.configure(state="normal")
                elif kind=="uart_done":self.uart_status_var.set(f"Completed: {value}");messagebox.showinfo("UART completed",f"Report saved to:\n{value}");self.uart_run_button.configure(state="normal")
                elif kind=="uart_error":self.uart_status_var.set(f"Failed: {value}");messagebox.showerror("UART measurement failed",str(value));self.uart_run_button.configure(state="normal")
                elif kind=="vga_done":self.vga_status_var.set(f"Completed: {value}");self.vga_run_button.configure(state="normal")
                elif kind=="vga_error":self.vga_status_var.set(f"Failed: {value}");messagebox.showerror("VGA measurement failed",str(value));self.vga_run_button.configure(state="normal")
                elif kind=="sgpio_done":self.sgpio_status_var.set(f"Completed: {value}");messagebox.showinfo("SGPIO completed",f"Report saved to:\n{value}");self.sgpio_run_button.configure(state="normal")
                elif kind=="sgpio_error":self.sgpio_status_var.set(f"Failed: {value}");messagebox.showerror("SGPIO measurement failed",str(value));self.sgpio_run_button.configure(state="normal")
                elif kind=="pesti_done":self.pesti_status_var.set(f"Completed: {value}");messagebox.showinfo("PESTI completed",f"Report saved to:\n{value}");self.pesti_run_button.configure(state="normal")
                elif kind=="pesti_error":self.pesti_status_var.set(f"Failed: {value}");messagebox.showerror("PESTI measurement failed",str(value));self.pesti_run_button.configure(state="normal")
        except queue.Empty:
            pass
        self.after(100, self._drain_events)

    def destroy(self) -> None:
        if self._i2c_cancel is not None:
            self._i2c_cancel.set()
        self._stop_netlist_extractor()
        if self.script_runner is not None:
            try:
                if self.script_runner.winfo_exists():
                    self.script_runner.destroy()
            except tk.TclError:
                pass
        if self.bmc_console is not None:
            try:
                if self.bmc_console.winfo_exists():
                    self.bmc_console.close()
            except tk.TclError:
                pass
        if self.scope:
            self.scope.close()
        super().destroy()
