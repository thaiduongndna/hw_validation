from ..core.dependencies import *
from ..core.models import *

class CustomSpecDialog(tk.Toplevel):
    """Session-local override table for report pass/fail specifications."""

    _NUMBER_PATTERN = re.compile(r"^\s*(-?(?:\d+(?:\.\d*)?|\.\d+))\s*$")

    def __init__(self, parent: tk.Misc, *, fields: tuple[tuple[str, str, str], ...] = CUSTOM_SPEC_FIELDS,
                 operators: dict[str, str] = CUSTOM_SPEC_OPERATORS,
                 drivers: tuple[str, str] = ("Master", "Slave"),
                 attribute: str = "custom_specs", status_variable: tk.StringVar | None = None,
                 protocol_name: str = "I2C") -> None:
        super().__init__(parent)
        self.parent_app = parent
        self.fields, self.operators, self.drivers = fields, operators, drivers
        self.attribute, self.status_variable, self.protocol_name = attribute, status_variable, protocol_name
        self.title(f"{protocol_name} custom report specifications")
        # A calm layered background lets the white protocol/viewer surfaces
        # read as floating cards while keeping the application high contrast.
        self.configure(bg="#EEF2F8")
        self.geometry("720x620")
        self.minsize(620, 420)
        self.resizable(True, True)
        self.transient(parent)
        self.grab_set()
        container = ttk.Frame(self, padding=14, style="App.TFrame")
        container.grid(sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)
        ttk.Label(container, text=f"{protocol_name} custom report specifications", style="Section.TLabel").grid(
            row=0, column=0, sticky="w")
        guidance = "Enter only the value in the displayed unit. Blank cells retain the automatic specification."
        if protocol_name == "I2C":
            guidance = "Enter a value in the displayed unit, optionally preceded by <, <=, > or >=. Use a profile for timing and logic thresholds."
        ttk.Label(container, text=guidance, wraplength=680).grid(
            row=1, column=0, sticky="w", pady=(3, 10))
        table_canvas = tk.Canvas(container, background="#F7F8FC", highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=table_canvas.yview)
        table_canvas.configure(yscrollcommand=scrollbar.set)
        table_canvas.grid(row=2, column=0, sticky="nsew")
        scrollbar.grid(row=2, column=1, sticky="ns", padx=(6, 0))
        table_host = ttk.Frame(table_canvas, style="App.TFrame")
        table_window = table_canvas.create_window((0, 0), window=table_host, anchor="nw")
        container.rowconfigure(2, weight=1)
        table_host.bind("<Configure>", lambda _event: table_canvas.configure(scrollregion=table_canvas.bbox("all")))
        table_canvas.bind("<Configure>", lambda event: table_canvas.itemconfigure(table_window, width=event.width))

        def scroll_table(event: tk.Event) -> str:
            # Windows delivers 120 units per mouse-wheel notch; retain a
            # sensible fallback for touchpads / alternate Tk platforms.
            delta = int(-event.delta / 120) if event.delta else 0
            table_canvas.yview_scroll(delta or -1, "units")
            return "break"

        table_canvas.bind("<MouseWheel>", scroll_table)
        table_host.bind("<MouseWheel>", scroll_table)
        for column, heading in enumerate(("Metric", "Unit", f"{drivers[0]} spec", f"{drivers[1]} spec")):
            ttk.Label(table_host, text=heading, style="Section.TLabel").grid(row=0, column=column, sticky="w", padx=(0, 10), pady=(0, 4))
        self.values: dict[tuple[str, str], tk.StringVar] = {}
        stored_specs = getattr(parent, attribute)
        for row, (key, label, unit) in enumerate(fields, start=1):
            ttk.Label(table_host, text=label).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Label(table_host, text=unit).grid(row=row, column=1, sticky="w", padx=(0, 10), pady=2)
            for column, driver in ((2, drivers[0]), (3, drivers[1])):
                previous = stored_specs.get(driver, {}).get(key)
                text = (f"{previous[0]} {previous[1]:g}" if protocol_name == "I2C" else f"{previous[1]:g}") if previous else ""
                variable = tk.StringVar(value=text)
                self.values[(driver, key)] = variable
                entry = ttk.Entry(table_host, textvariable=variable, width=18)
                entry.grid(row=row, column=column, sticky="ew", padx=(0, 8), pady=2)
                entry.bind("<MouseWheel>", scroll_table)
        actions = ttk.Frame(container, style="App.TFrame")
        actions.grid(row=3, column=0, sticky="e", pady=(12, 0))
        ttk.Button(actions, text="Clear all", command=self.clear, style="Secondary.TButton").grid(row=0, column=0, padx=(0, 8))
        ttk.Button(actions, text="Apply", command=self.apply, style="Primary.TButton").grid(row=0, column=1)

    def clear(self) -> None:
        for variable in self.values.values():
            variable.set("")

    def apply(self) -> None:
        overrides: dict[str, dict[str, tuple[str, float]]] = {driver: {} for driver in self.drivers}
        for (driver, key), variable in self.values.items():
            text = variable.get().strip()
            if not text:
                continue
            comparison = self.operators[key]
            if self.protocol_name == "I2C":
                rule = re.match(r"^(<=|>=|<|>)\s*", text)
                if rule:
                    comparison, text = rule.group(1), text[rule.end():]
            matched = self._NUMBER_PATTERN.fullmatch(text)
            if not matched:
                messagebox.showerror("Invalid custom spec", f"{key}: enter a numeric value only.", parent=self)
                return
            overrides[driver][key] = (comparison, float(matched.group(1)))
        setattr(self.parent_app, self.attribute, overrides)
        count = sum(len(specs) for specs in overrides.values())
        if self.status_variable is not None:
            self.status_variable.set(f"{self.protocol_name} custom specs active: {count} override(s).")
        self.destroy()


class BMCSshConsole(tk.Toplevel):
    """Interactive SSH, Telnet, and USB-serial terminal for board bring-up."""

    def __init__(self, parent: tk.Misc, *, before_send=None, after_send=None, on_output=None) -> None:
        super().__init__(parent)
        self._before_send = before_send
        self._after_send = after_send
        self._on_output = on_output
        self._send_in_progress = False
        self.title("Console")
        self.geometry("980x650")
        self.minsize(720, 430)
        self.configure(bg="#F7F8FC")
        self.transient(parent)
        self.host_var = tk.StringVar()
        self.user_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.transport_var = tk.StringVar(value="SSH")
        self.port_var = tk.StringVar(value="22")
        self.status_var = tk.StringVar(value="Choose SSH, Telnet, local ttyUSB, or remote ttyUSB.")
        self._client = None
        self._channel = None
        self._socket: socket.socket | None = None
        self._serial = None
        self._connection_kind: str | None = None
        self._remote_host_client = None
        self._remote_host_name = ""
        self._reader_stop = threading.Event()
        self._reader: threading.Thread | None = None
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.close)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        credentials = ttk.LabelFrame(self, text="Console connection", padding=12)
        credentials.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        credentials.columnconfigure(2, weight=1)
        ttk.Label(credentials, text="Transport:").grid(row=0, column=0, sticky="w")
        self.transport_box = ttk.Combobox(
            credentials, textvariable=self.transport_var, state="readonly", width=18,
            values=("SSH", "Telnet", "ttyUSB (local)", "ttyUSB (remote host)"),
        )
        self.transport_box.grid(row=0, column=1, sticky="w", padx=(6, 14))
        self.transport_box.bind("<<ComboboxSelected>>", lambda _event: self._transport_changed())
        self.transport_hint = ttk.Label(credentials, style="Status.TLabel")
        self.transport_hint.grid(row=0, column=2, sticky="w")
        self.transport_details = ttk.Frame(credentials)
        self.transport_details.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        self.transport_details.columnconfigure(0, weight=1)
        self._transport_frames: dict[str, ttk.Frame] = {}
        self._port_boxes: list[ttk.Combobox] = []

        def detail_frame(kind: str) -> ttk.Frame:
            frame = ttk.Frame(self.transport_details)
            frame.columnconfigure(1, weight=1)
            self._transport_frames[kind] = frame
            return frame

        def port_box(parent: ttk.Frame) -> ttk.Combobox:
            box = ttk.Combobox(parent, textvariable=self.port_var, width=18)
            self._port_boxes.append(box)
            return box

        ssh = detail_frame("SSH")
        ttk.Label(ssh, text="BMC IP / hostname:").grid(row=0, column=0, sticky="w")
        ttk.Entry(ssh, textvariable=self.host_var, width=29).grid(row=0, column=1, sticky="ew", padx=(6, 14))
        ttk.Label(ssh, text="SSH port:").grid(row=0, column=2, sticky="w")
        port_box(ssh).grid(row=0, column=3, sticky="w", padx=(6, 14))
        ttk.Label(ssh, text="Username:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(ssh, textvariable=self.user_var, width=20).grid(row=1, column=1, sticky="ew", padx=(6, 14), pady=(8, 0))
        ttk.Label(ssh, text="Password:").grid(row=1, column=2, sticky="w", pady=(8, 0))
        ttk.Entry(ssh, textvariable=self.password_var, show="•", width=20).grid(row=1, column=3, sticky="w", padx=(6, 14), pady=(8, 0))

        telnet = detail_frame("Telnet")
        ttk.Label(telnet, text="Telnet IP / hostname:").grid(row=0, column=0, sticky="w")
        ttk.Entry(telnet, textvariable=self.host_var, width=29).grid(row=0, column=1, sticky="ew", padx=(6, 14))
        ttk.Label(telnet, text="TCP port:").grid(row=0, column=2, sticky="w")
        port_box(telnet).grid(row=0, column=3, sticky="w", padx=(6, 0))
        ttk.Label(telnet, text="Port format: 70xx (xx is the target console port number).",
                  style="Status.TLabel").grid(row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))

        local_tty = detail_frame("ttyUSB (local)")
        ttk.Label(local_tty, text="Local serial port:").grid(row=0, column=0, sticky="w")
        port_box(local_tty).grid(row=0, column=1, sticky="w", padx=(6, 0))
        ttk.Label(local_tty, text="Connect the USB cable directly to this Windows PC.  Serial: 115200 8N1.", style="Status.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        remote_tty = detail_frame("ttyUSB (remote host)")
        ttk.Label(remote_tty, text="Host IP / hostname:").grid(row=0, column=0, sticky="w")
        ttk.Entry(remote_tty, textvariable=self.host_var, width=25).grid(row=0, column=1, sticky="ew", padx=(6, 14))
        ttk.Label(remote_tty, text="ttyUSB device:").grid(row=0, column=2, sticky="w")
        port_box(remote_tty).grid(row=0, column=3, sticky="w", padx=(6, 0))
        remote_actions = ttk.Frame(remote_tty)
        # Keep remote-port actions on their own row.  Sharing the password
        # row made the first button (Scan ttyUSB) visually overlap and vanish.
        remote_actions.grid(row=2, column=0, columnspan=5, sticky="e", pady=(10, 0))
        self.remote_scan_button = ttk.Button(remote_actions, text="Scan ttyUSB", command=self.scan_ttyusb,
                                              width=14, style="Secondary.TButton")
        self.remote_scan_button.pack(side="left", padx=(0, 6))
        self.test_port_button = ttk.Button(remote_actions, text="Test access", command=self.test_remote_ttyusb,
                                           width=14, style="Secondary.TButton")
        self.test_port_button.pack(side="left", padx=(0, 6))
        self.open_port_button = ttk.Button(remote_actions, text="Open port", command=self.open_remote_ttyusb,
                                           width=14, style="Primary.TButton")
        self.open_port_button.pack(side="left", padx=(0, 6))
        self.close_port_button = ttk.Button(remote_actions, text="Close port", command=self.close_remote_ttyusb,
                                            width=14, state="disabled", style="Secondary.TButton")
        self.close_port_button.pack(side="left")
        ttk.Label(remote_tty, text="Username:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(remote_tty, textvariable=self.user_var, width=20).grid(row=1, column=1, sticky="ew", padx=(6, 14), pady=(8, 0))
        ttk.Label(remote_tty, text="Password:").grid(row=1, column=2, sticky="w", pady=(8, 0))
        ttk.Entry(remote_tty, textvariable=self.password_var, show="•", width=20).grid(row=1, column=3, sticky="w", padx=(6, 10), pady=(8, 0))

        actions = ttk.Frame(credentials)
        actions.grid(row=0, column=3, sticky="e")
        self.connect_button = ttk.Button(actions, text="Connect", command=self.connect, width=14, style="Primary.TButton")
        self.connect_button.pack(side="left", padx=(0, 7))
        self.disconnect_button = ttk.Button(actions, text="Disconnect", command=self.disconnect,
                                            width=14, state="disabled", style="Secondary.TButton")
        self.disconnect_button.pack(side="left", padx=(0, 7))
        self.scan_button = ttk.Button(actions, text="Scan ttyUSB", command=self.scan_ttyusb,
                                      width=14, style="Secondary.TButton")
        ttk.Label(credentials, textvariable=self.status_var, style="Status.TLabel").grid(
            row=2, column=0, columnspan=5, sticky="ew", pady=(10, 0))
        terminal_frame = ttk.LabelFrame(self, text="BMC terminal", padding=8)
        terminal_frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        terminal_frame.columnconfigure(0, weight=1)
        terminal_frame.rowconfigure(0, weight=1)
        self.terminal = tk.Text(terminal_frame, bg="#0B1220", fg="#E2E8F0", insertbackground="#FFFFFF",
                                selectbackground="#1D4ED8", font=("Cascadia Mono", 10), wrap="word",
                                borderwidth=0, relief="flat", state="disabled")
        scrollbar = ttk.Scrollbar(terminal_frame, orient="vertical", command=self.terminal.yview)
        self.terminal.configure(yscrollcommand=scrollbar.set)
        self.terminal.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        command_bar = ttk.Frame(terminal_frame)
        command_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        command_bar.columnconfigure(1, weight=1)
        ttk.Label(command_bar, text="Command:").grid(row=0, column=0, sticky="w")
        self.command_var = tk.StringVar()
        self._command_history: list[str] = []
        self._history_index: int | None = None
        self.command_entry = ttk.Entry(command_bar, textvariable=self.command_var)
        self.command_entry.grid(row=0, column=1, sticky="ew", padx=(8, 8))
        self.command_entry.bind("<Return>", lambda _event: self.send_command())
        self.command_entry.bind("<Up>", self._history_previous)
        self.command_entry.bind("<Down>", self._history_next)
        self.send_button = ttk.Button(command_bar, text="Send", command=self.send_command,
                                      state="disabled", style="Primary.TButton")
        self.send_button.grid(row=0, column=2)
        self._transport_changed()
        self.transport_box.focus_set()

    def _transport_changed(self) -> None:
        """Adapt fields without discarding values already entered by the user."""
        kind = self.transport_var.get()
        for frame in self._transport_frames.values():
            frame.grid_forget()
        self._transport_frames[kind].grid(row=0, column=0, sticky="ew")
        remote_tty = kind == "ttyUSB (remote host)"
        local_tty = kind == "ttyUSB (local)"
        if kind == "Telnet":
            # A Telnet endpoint is not a Windows COM port.  Leave the field
            # intentionally blank so the operator explicitly enters 70xx.
            self.port_var.set("")
            for box in self._port_boxes:
                box.configure(values=())
        elif local_tty or remote_tty:
            current_port = self.port_var.get().strip()
            if remote_tty and (current_port in {"", "22", "7017"} or current_port.upper().startswith("COM")):
                self.port_var.set("/dev/ttyUSB0")
            elif local_tty and (current_port in {"", "22", "7017"} or current_port.startswith("/dev/")):
                self.port_var.set("COM1")
        else:
            if self.port_var.get() in {"", "7017"} or self.port_var.get().upper().startswith("COM"):
                self.port_var.set("22")
        hints = {
            "SSH": "Remote shell through SSH.",
            "Telnet": "TCP terminal; enter port as 70xx (xx is the target port number).",
            "ttyUSB (local)": "USB cable connected directly to this PC.",
            "ttyUSB (remote host)": "USB cable connected to another Linux host through SSH.",
        }
        self.transport_hint.configure(text=hints[kind])
        if local_tty:
            self.scan_button.pack(side="left")
        else:
            self.scan_button.pack_forget()
        remote_connected = self._remote_host_client is not None
        if remote_tty:
            self.connect_button.configure(text="Connect host")
            self.disconnect_button.configure(text="Disconnect host", state="normal" if remote_connected else "disabled")
            self.remote_scan_button.configure(state="normal" if remote_connected else "disabled")
            self.test_port_button.configure(state="normal" if remote_connected else "disabled")
            port_open = self._connection_kind == "ttyUSB (remote host)"
            self.open_port_button.configure(state="disabled" if not remote_connected or port_open else "normal")
            self.close_port_button.configure(state="normal" if port_open else "disabled")
        else:
            self.connect_button.configure(text="Connect")
            self.disconnect_button.configure(text="Disconnect", state="normal" if self._connection_kind else "disabled")

    def _append(self, text: str) -> None:
        if not self.winfo_exists():
            return
        if self._on_output:
            self._on_output(text)
        self.terminal.configure(state="normal")
        self.terminal.insert("end", text)
        # Keep a long-running BMC console responsive without unbounded Tk text.
        if int(self.terminal.index("end-1c").split(".")[0]) > 5_000:
            self.terminal.delete("1.0", "1000.0")
        self.terminal.see("end")
        self.terminal.configure(state="disabled")

    def connect(self) -> None:
        kind = self.transport_var.get()
        host, user, password, port = (self.host_var.get().strip(), self.user_var.get().strip(),
                                      self.password_var.get(), self.port_var.get().strip())
        if kind != "ttyUSB (local)" and not host:
            messagebox.showerror("Host required", "Enter the BMC/host IP address or hostname.")
            return
        if kind != "ttyUSB (remote host)" and not port:
            messagebox.showerror("Port required", "Enter a TCP port or serial device.")
            return
        if kind in {"SSH", "ttyUSB (remote host)"} and paramiko is None:
            messagebox.showerror("SSH unavailable", "Paramiko is not installed. Install it with: python -m pip install paramiko")
            return
        if kind == "ttyUSB (local)" and serial is None:
            messagebox.showerror("Serial unavailable", "PySerial is not installed. Install it with: python -m pip install pyserial")
            return
        self.connect_button.configure(state="disabled")
        self.status_var.set(f"Connecting via {kind}…")
        worker = {
            "SSH": self._connect_worker,
            "Telnet": self._connect_telnet_worker,
            "ttyUSB (local)": self._connect_local_tty_worker,
            "ttyUSB (remote host)": self._connect_remote_host_worker,
        }[kind]
        threading.Thread(target=worker, args=(host, user, password, port), daemon=True).start()

    def _connect_worker(self, host: str, user: str, password: str, port_text: str = "22") -> None:
        client = None
        try:
            client = paramiko.SSHClient()
            client.load_system_host_keys()
            # BMCs are often provisioned without a pre-seeded known_hosts
            # entry. The UI reports this trust-on-first-use behavior locally.
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            connection_args = {
                "hostname": host,
                "port": int(port_text or "22"),
                "timeout": 12,
                "banner_timeout": 12,
                "auth_timeout": 12,
            }
            # Empty credential fields are intentional: Paramiko can then use
            # the logged-in Windows user's SSH identity, local SSH keys,
            # ssh-agent, or a BMC that permits SSH without a password.
            if user:
                connection_args["username"] = user
            if password:
                connection_args.update(password=password, look_for_keys=False, allow_agent=False)
            else:
                connection_args.update(look_for_keys=True, allow_agent=True)
            client.connect(**connection_args)
            channel = client.invoke_shell(term="vt100", width=160, height=48)
            self.after(0, self._connected, "SSH", client, channel, host)
        except Exception as error:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
            self.after(0, self._connect_failed, str(error))

    def _connect_telnet_worker(self, host: str, _user: str, _password: str, port_text: str) -> None:
        try:
            connection = socket.create_connection((host, int(port_text)), timeout=12)
            connection.settimeout(.25)
            self.after(0, self._connected, "Telnet", None, connection, f"{host}:{port_text}")
        except Exception as error:
            self.after(0, self._connect_failed, str(error))

    def _connect_local_tty_worker(self, _host: str, _user: str, _password: str, device: str) -> None:
        try:
            selected = device if device.upper().startswith("COM") else f"COM{device}" if device.isdigit() else device
            connection = serial.Serial(selected, baudrate=115200, bytesize=8, parity="N", stopbits=1,
                                       timeout=.2, write_timeout=3)
            self.after(0, self._connected, "ttyUSB (local)", None, connection, selected)
        except Exception as error:
            self.after(0, self._connect_failed, str(error))

    def _connect_remote_host_worker(self, host: str, user: str, password: str, _device: str) -> None:
        client = None
        try:
            client = self._make_ssh_client(host, user, password)
            self.after(0, self._remote_host_connected, client, host)
        except Exception as error:
            if client is not None:
                client.close()
            self.after(0, self._connect_failed, str(error))

    def _remote_host_connected(self, client, host: str) -> None:
        self._remote_host_client, self._remote_host_name = client, host
        self.connect_button.configure(state="disabled", text="Connect host")
        self.disconnect_button.configure(state="normal", text="Disconnect host")
        self.remote_scan_button.configure(state="normal")
        self.test_port_button.configure(state="normal")
        self.open_port_button.configure(state="normal")
        self.status_var.set(f"Host connected via SSH: {host}. Select a ttyUSB device, then Test access or Open port.")
        self._append(f"\nConnected to remote host {host}. ttyUSB port is not open yet.\n")

    def open_remote_ttyusb(self) -> None:
        client = self._remote_host_client
        device = self.port_var.get().strip()
        if client is None:
            messagebox.showwarning("Remote ttyUSB", "Connect host first.", parent=self)
            return
        if not re.fullmatch(r"/dev/tty(?:USB|ACM)\d+", device):
            messagebox.showwarning("Remote ttyUSB", "Choose a scanned /dev/ttyUSBx or /dev/ttyACMx device.", parent=self)
            return
        self.open_port_button.configure(state="disabled")
        self.status_var.set(f"Opening {device} on {self._remote_host_name}…")
        threading.Thread(target=self._open_remote_tty_worker, args=(client, device), daemon=True).start()

    def _open_remote_tty_worker(self, client, device: str) -> None:
        try:
            channel = client.get_transport().open_session()
            channel.get_pty(term="vt100", width=160, height=48)
            # stdin is written to the USB device while the background reader
            # continuously returns its output over the SSH channel.
            channel.exec_command(f"sh -c 'stty -F {device} 115200 raw -echo; cat < {device} & cat > {device}'")
            self.after(0, self._remote_port_opened, channel, device)
        except Exception as error:
            self.after(0, self._remote_port_failed, str(error))

    def _remote_port_opened(self, channel, device: str) -> None:
        self._connection_kind, self._channel = "ttyUSB (remote host)", channel
        self._reader_stop.clear()
        self.close_port_button.configure(state="normal")
        self.open_port_button.configure(state="disabled")
        self.send_button.configure(state="normal")
        self.command_entry.focus_set()
        self.status_var.set(f"Host: {self._remote_host_name} connected. Serial: {device} open at 115200 8N1.")
        self._append(f"\nOpened remote serial port {device} on {self._remote_host_name}.\n")
        self._reader = threading.Thread(target=self._read_worker, daemon=True)
        self._reader.start()

    def _remote_port_failed(self, error: str) -> None:
        self.open_port_button.configure(state="normal" if self._remote_host_client is not None else "disabled")
        self.status_var.set(f"Could not open remote ttyUSB: {error}")
        self._append(f"\n[Remote ttyUSB open failed] {error}\n")

    def close_remote_ttyusb(self) -> None:
        if self._connection_kind == "ttyUSB (remote host)":
            self._release_connection()
        if self._remote_host_client is not None:
            self.status_var.set(f"Host: {self._remote_host_name} connected. Serial port closed.")
            self.open_port_button.configure(state="normal")
            self.close_port_button.configure(state="disabled")

    def disconnect_remote_host(self) -> None:
        self.close_remote_ttyusb()
        client, self._remote_host_client = self._remote_host_client, None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        self._remote_host_name = ""
        self._transport_changed()
        self.connect_button.configure(state="normal", text="Connect host")
        self.status_var.set("Remote host disconnected.")

    def test_remote_ttyusb(self) -> None:
        client = self._remote_host_client
        device = self.port_var.get().strip()
        if client is None:
            messagebox.showwarning("Remote ttyUSB", "Connect host first.", parent=self)
            return
        if not re.fullmatch(r"/dev/tty(?:USB|ACM)\d+", device):
            messagebox.showwarning("Remote ttyUSB", "Choose a scanned /dev/ttyUSBx or /dev/ttyACMx device.", parent=self)
            return
        self.test_port_button.configure(state="disabled")
        self.status_var.set(f"Testing read/write access to {device}…")
        threading.Thread(target=self._test_remote_tty_worker, args=(client, device), daemon=True).start()

    def _test_remote_tty_worker(self, client, device: str) -> None:
        try:
            command = f"test -c {device} && test -r {device} && test -w {device}; code=$?; echo ACCESS_RESULT:$code; (fuser {device} 2>/dev/null || true)"
            _stdin, stdout, stderr = client.exec_command(command, timeout=15)
            output = stdout.read().decode("utf-8", "replace") + stderr.read().decode("utf-8", "replace")
            self.after(0, self._remote_tty_test_result, device, output)
        except Exception as error:
            self.after(0, self._remote_tty_test_result, device, f"ERROR: {error}")

    def _remote_tty_test_result(self, device: str, output: str) -> None:
        self.test_port_button.configure(state="normal" if self._remote_host_client is not None else "disabled")
        accessible = "ACCESS_RESULT:0" in output
        result = "read/write access OK" if accessible else "cannot read/write; check permissions or cable"
        self.status_var.set(f"{device}: {result}.")
        self._append(f"\n[Remote ttyUSB test: {device}] {result}\n{output.strip()}\n")

    @staticmethod
    def _make_ssh_client(host: str, user: str, password: str, port: int = 22):
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        options = {"hostname": host, "port": port, "timeout": 12, "banner_timeout": 12, "auth_timeout": 12}
        if user:
            options["username"] = user
        if password:
            options.update(password=password, look_for_keys=False, allow_agent=False)
        else:
            options.update(look_for_keys=True, allow_agent=True)
        client.connect(**options)
        return client

    def _connected(self, kind: str, client, channel, target: str) -> None:
        self._connection_kind, self._client, self._channel = kind, client, channel
        self._socket = channel if kind == "Telnet" else None
        self._serial = channel if kind == "ttyUSB (local)" else None
        # Keep the entered credential visible (masked) after connection so a
        # reconnect does not require retyping it.
        self._reader_stop.clear()
        hint = " Use Ctrl+Z then exit (or Disconnect) to leave Telnet." if kind == "Telnet" else ""
        self.status_var.set(f"Connected to {target} via {kind}.{hint}")
        self._append(f"\nConnected to {target} via {kind}.\n")
        self.disconnect_button.configure(state="normal")
        self.send_button.configure(state="normal")
        self.command_entry.focus_set()
        self._reader = threading.Thread(target=self._read_worker, daemon=True)
        self._reader.start()

    def _connect_failed(self, error: str) -> None:
        self.connect_button.configure(state="normal")
        self.status_var.set(f"SSH connection failed: {error}")
        self._append(f"\n[SSH connection failed] {error}\n")

    def _read_worker(self) -> None:
        while not self._reader_stop.is_set():
            channel = self._channel
            try:
                kind = self._connection_kind
                output = ""
                if kind == "Telnet":
                    connection = self._socket
                    if connection is None:
                        break
                    try:
                        output = connection.recv(65535).decode("utf-8", errors="replace")
                    except socket.timeout:
                        continue
                    if not output:
                        break
                elif kind == "ttyUSB (local)":
                    connection = self._serial
                    if connection is None or not connection.is_open:
                        break
                    output = connection.read(max(1, connection.in_waiting)).decode("utf-8", errors="replace")
                    if not output:
                        continue
                elif channel is None or channel.closed:
                    break
                elif channel.recv_ready():
                    output = channel.recv(65535).decode("utf-8", errors="replace")
                else:
                    time.sleep(.04)
                    continue
                if output:
                    self.after(0, self._append, output)
            except Exception as error:
                if not self._reader_stop.is_set():
                    self.after(0, self._append, f"\n[SSH read error] {error}\n")
                break
        if not self._reader_stop.is_set():
            self.after(0, self._remote_closed)

    def _remote_closed(self) -> None:
        self.status_var.set(f"{self._connection_kind or 'Console'} session closed by remote.")
        self._release_connection()

    def send_command(self) -> None:
        command = self.command_var.get().strip()
        kind = self._connection_kind
        if not command or kind is None or self._send_in_progress:
            return
        permission = self._before_send() if self._before_send else True
        if not permission:
            return
        transport = self._socket if kind == "Telnet" else self._serial if kind == "ttyUSB (local)" else self._channel
        if transport is None:
            return
        self._send_in_progress = True
        self.command_var.set("")
        self.send_button.configure(state="disabled")

        def send() -> None:
            error = None
            try:
                if isinstance(permission, tuple):
                    permission[1]()
                if kind == "ttyUSB (local)":
                    payload = (command + "\r\n").encode("utf-8")
                    if transport.write(payload) != len(payload):
                        raise OSError("Incomplete UART command write.")
                else:
                    ending = "\r\n" if kind == "Telnet" else "\r"
                    transport.sendall((command + ending).encode("utf-8"))
            except Exception as failure:
                error = failure
            self.after(0, self._complete_send, command, kind, permission, error)

        threading.Thread(target=send, daemon=True).start()

    def _complete_send(self, command: str, kind: str, permission, error: Exception | None) -> None:
        self._send_in_progress = False
        if self._after_send:
            self._after_send(command, permission, error)
        if error:
            self._append(f"\n[{kind} send error] {error}\n")
            if self._connection_kind is not None:
                self.send_button.configure(state="normal")
            return
        if not self._command_history or self._command_history[-1] != command:
            self._command_history.append(command)
        self._history_index = None
        if self._connection_kind is not None:
            self.send_button.configure(state="normal")

    def _history_previous(self, _event: tk.Event | None = None) -> str:
        """Put the preceding sent BMC command in the command entry."""
        if not self._command_history:
            return "break"
        if self._history_index is None:
            self._history_index = len(self._command_history) - 1
        else:
            self._history_index = max(0, self._history_index - 1)
        self.command_var.set(self._command_history[self._history_index])
        self.command_entry.icursor("end")
        return "break"

    def _history_next(self, _event: tk.Event | None = None) -> str:
        """Put the following sent BMC command in the command entry."""
        if self._history_index is None:
            return "break"
        if self._history_index >= len(self._command_history) - 1:
            self._history_index = None
            self.command_var.set("")
        else:
            self._history_index += 1
            self.command_var.set(self._command_history[self._history_index])
        self.command_entry.icursor("end")
        return "break"

    def _release_connection(self) -> None:
        self._reader_stop.set()
        channel, client, connection, serial_connection = self._channel, self._client, self._socket, self._serial
        self._channel, self._client, self._socket, self._serial, self._connection_kind = None, None, None, None, None
        for item in (connection, serial_connection):
            if item is not None:
                try:
                    item.close()
                except Exception:
                    pass
        if channel is not None:
            try:
                channel.close()
            except Exception:
                pass
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        if self.winfo_exists():
            remote_host_active = (self.transport_var.get() == "ttyUSB (remote host)"
                                  and self._remote_host_client is not None)
            self.connect_button.configure(state="disabled" if remote_host_active else "normal")
            self.disconnect_button.configure(state="normal" if remote_host_active else "disabled")
            if remote_host_active:
                self.remote_scan_button.configure(state="normal")
                self.test_port_button.configure(state="normal")
                self.open_port_button.configure(state="normal")
                self.close_port_button.configure(state="disabled")
            self.send_button.configure(state="disabled")

    def disconnect(self) -> None:
        if self.transport_var.get() == "ttyUSB (remote host)" and self._remote_host_client is not None:
            self.disconnect_remote_host()
            return
        if self._connection_kind == "Telnet" and self._socket is not None:
            try:
                # Mirrors the requested terminal exit flow: Ctrl+Z, then exit.
                self._socket.sendall(b"\x1aexit\r\n")
            except OSError:
                pass
        self._release_connection()
        if self.winfo_exists():
            self.status_var.set("Disconnected from BMC.")
            self._append("\nDisconnected.\n")

    def close(self) -> None:
        self._release_connection()
        client, self._remote_host_client = self._remote_host_client, None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        self.destroy()

    def scan_ttyusb(self) -> None:
        kind = self.transport_var.get()
        if kind == "ttyUSB (local)":
            if serial_list_ports is None:
                messagebox.showerror("Serial unavailable", "PySerial is not installed.")
                return
            found = self._local_ttyusb_ports()
            self._show_ttyusb_scan(found, "local PC")
            return
        if kind != "ttyUSB (remote host)":
            return
        client = self._remote_host_client
        if client is None:
            messagebox.showwarning("Remote ttyUSB", "Connect host first, then scan its ttyUSB ports.", parent=self)
            return
        self.remote_scan_button.configure(state="disabled")
        self.status_var.set(f"Scanning ttyUSB ports on {self._remote_host_name}…")
        threading.Thread(target=self._scan_remote_ttyusb_worker,
                         args=(client, self._remote_host_name), daemon=True).start()

    @staticmethod
    def _local_ttyusb_ports() -> list[tuple[str, str]]:
        """List Windows serial ports even when a vendor driver hides from WMI.

        PySerial is the primary source.  The SERIALCOMM registry fallback is
        useful for USB-UART bridges which are present but briefly not reported
        by the Windows PnP enumeration service.
        """
        found: dict[str, str] = {}
        if serial_list_ports is not None:
            for item in serial_list_ports.comports():
                device = str(item.device).strip()
                if device:
                    found[device.upper()] = item.description or "Serial device"
        if os.name == "nt":
            try:
                import winreg
                key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
                index = 0
                while True:
                    try:
                        _name, device, _kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    if str(device).strip():
                        found.setdefault(str(device).strip().upper(), "Windows serial port")
                    index += 1
                winreg.CloseKey(key)
            except OSError:
                pass
        return sorted(((device, description) for device, description in found.items()),
                      key=lambda item: int(re.sub(r"\D", "", item[0]) or "0"))

    def _scan_remote_ttyusb_worker(self, client, host: str) -> None:
        try:
            _stdin, stdout, _stderr = client.exec_command("ls -1 /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true", timeout=15)
            found = [(line.strip(), "remote USB serial") for line in stdout.read().decode("utf-8", "replace").splitlines() if line.strip()]
            self.after(0, self._show_ttyusb_scan, found, host)
        except Exception as error:
            self.after(0, self._remote_scan_failed, str(error))

    def _remote_scan_failed(self, error: str) -> None:
        self.remote_scan_button.configure(state="normal" if self._remote_host_client is not None else "disabled")
        self.status_var.set(f"ttyUSB scan failed: {error}")
        self._append(f"\n[Remote ttyUSB scan failed] {error}\n")

    def _show_ttyusb_scan(self, found: list[tuple[str, str]], target: str) -> None:
        self.scan_button.configure(state="normal")
        self.remote_scan_button.configure(state="normal" if self._remote_host_client is not None else "disabled")
        values = [name for name, _description in found]
        for box in self._port_boxes:
            box.configure(values=values)
        if values:
            self.port_var.set(values[0])
            self.status_var.set(f"Found {len(values)} USB serial port(s) on {target}.")
            messagebox.showinfo("ttyUSB scan", "\n".join(f"{name} — {description}" for name, description in found), parent=self)
        else:
            self.status_var.set(f"No ttyUSB/ttyACM port found on {target}.")
            messagebox.showinfo("ttyUSB scan", f"No ttyUSB/ttyACM port found on {target}.", parent=self)


class ScriptRunner(tk.Toplevel):
    """Run a user-selected Windows Python or Bash script without blocking Tk."""

    def __init__(self, parent: tk.Misc, default_script: Path,
                 configure_scope: Callable[[], str] | None = None,
                 trigger_scope: Callable[[], str] | None = None,
                 scope_needs_recapture: Callable[[], bool] | None = None,
                 script_environment: Callable[[], dict[str, str]] | None = None,
                 scope_is_connected: Callable[[], bool] | None = None,
                 prepare_scope_retry: Callable[[], str] | None = None,
                 begin_scope_config: Callable[[], None] | None = None) -> None:
        super().__init__(parent)
        self.title("Script Runner")
        self.geometry("840x520")
        self.minsize(650, 360)
        self.configure(bg="#F7F8FC")
        self.transient(parent)
        self.script_var = tk.StringVar(value=str(default_script))
        self.status_var = tk.StringVar(value="Select a Python or Bash script, then run it.")
        self._configure_scope = configure_scope
        self._trigger_scope = trigger_scope
        self._scope_needs_recapture = scope_needs_recapture
        self._script_environment = script_environment
        self._scope_is_connected = scope_is_connected
        self._prepare_scope_retry = prepare_scope_retry
        self._begin_scope_config = begin_scope_config
        self.trigger_scope_var = tk.BooleanVar(value=False)
        self._running = False
        self._build_ui()
        self.refresh_scope_state()

    def _scope_actions_available(self) -> bool:
        """Only the already-connected main VISA session may drive a scope."""
        try:
            return bool(self._scope_is_connected and self._scope_is_connected())
        except Exception:
            return False

    def refresh_scope_state(self) -> None:
        """Synchronise Script controls with the main-window VISA connection."""
        if not self.winfo_exists() or self._running:
            return
        connected = self._scope_actions_available()
        self.config_scope_button.configure(
            state="normal" if self._configure_scope and connected else "disabled")
        self.trigger_scope_button.configure(
            state="normal" if self._trigger_scope and connected else "disabled")
        if not connected:
            self.trigger_scope_var.set(False)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        controls = ttk.LabelFrame(self, text="Script", padding=12)
        controls.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        controls.columnconfigure(0, weight=1)
        ttk.Entry(controls, textvariable=self.script_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(controls, text="Browse…", command=self.browse,
                   style="Secondary.TButton").grid(row=0, column=1, padx=(8, 8))
        self.run_button = ttk.Button(controls, text="Run script", command=self.run,
                                     style="Primary.TButton")
        self.run_button.grid(row=0, column=2)
        self.config_scope_button = ttk.Button(
            controls, text="Config scope", command=self.run_and_configure_scope,
            style="Secondary.TButton", state="normal" if self._configure_scope else "disabled",
        )
        self.config_scope_button.grid(row=0, column=3, padx=(8, 0))
        self.trigger_scope_button = ttk.Checkbutton(
            controls, text="Trigger scope (Single)", variable=self.trigger_scope_var,
            state="normal" if self._trigger_scope else "disabled",
        )
        self.trigger_scope_button.grid(row=1, column=0, columnspan=4, sticky="w", pady=(9, 0))
        ttk.Label(self, textvariable=self.status_var, style="Status.TLabel").grid(
            row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        output_host = ttk.LabelFrame(self, text="Script output", padding=8)
        output_host.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))
        output_host.columnconfigure(0, weight=1)
        output_host.rowconfigure(0, weight=1)
        self.output = tk.Text(output_host, bg="#0B1220", fg="#E2E8F0", insertbackground="#FFFFFF",
                              selectbackground="#1D4ED8", font=("Cascadia Mono", 10), wrap="word",
                              borderwidth=0, relief="flat", state="disabled")
        scrollbar = ttk.Scrollbar(output_host, orient="vertical", command=self.output.yview)
        self.output.configure(yscrollcommand=scrollbar.set)
        self.output.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

    def browse(self) -> None:
        filename = filedialog.askopenfilename(
            parent=self,
            initialdir=str(Path(self.script_var.get()).parent),
            filetypes=(("Windows Python scripts", "*.py"), ("Bash scripts", "*.sh"),
                       ("All files", "*.*")),
        )
        if filename:
            self.script_var.set(filename)

    @staticmethod
    def _bash_executable() -> str | None:
        """Find Git Bash/WSL Bash on Windows, or Bash on a native host."""
        candidates = [r"C:\Program Files\Git\bin\bash.exe",
                      r"C:\Program Files\Git\usr\bin\bash.exe",
                      shutil.which("bash"), shutil.which("bash.exe"),
                      r"C:\Windows\System32\bash.exe"]
        return next((candidate for candidate in candidates if candidate and Path(candidate).is_file()), None)

    @staticmethod
    def _script_argument(bash: str, script: Path) -> str:
        """Convert a Windows path only for the legacy WSL Bash launcher."""
        lowered = str(bash).replace("/", "\\").casefold()
        if "\\windowsapps\\bash.exe" not in lowered and "\\system32\\bash.exe" not in lowered:
            return str(script)
        drive, tail = os.path.splitdrive(str(script.resolve()))
        if drive:
            relative = tail.replace("\\", "/").lstrip("/")
            return f"/mnt/{drive[0].lower()}/{relative}"
        return str(script)

    def _append_output(self, text: str) -> None:
        if not self.winfo_exists():
            return
        self.output.configure(state="normal")
        self.output.insert("end", text)
        self.output.see("end")
        self.output.configure(state="disabled")

    def run(self) -> None:
        self._start_run(configure_scope=False)

    def run_and_configure_scope(self) -> None:
        """Run the selected traffic script, then fit the newest scope frame."""
        self._start_run(configure_scope=True)

    def _start_run(self, configure_scope: bool) -> None:
        if self._running:
            return
        if configure_scope and self._configure_scope is None:
            return
        # A normal Run only needs a scope when the user explicitly requested
        # a Single acquisition.  Config scope, on the other hand, must always
        # verify and arm the scope *before* the traffic script: that capture
        # is the input used to derive the new display settings.
        trigger_scope = configure_scope or bool(self.trigger_scope_var.get())
        if trigger_scope and not self._scope_actions_available():
            messagebox.showerror(
                "Scope connection required",
                "Connect the oscilloscope from the main GUI in VISA mode before using Config scope or Trigger scope.",
                parent=self,
            )
            return
        if trigger_scope and self._trigger_scope is None:
            messagebox.showerror("Script Runner", "Scope trigger control is unavailable.", parent=self)
            return
        if configure_scope and self._begin_scope_config is not None:
            try:
                # A button press starts one fresh deterministic transaction;
                # re-triggered captures inside it retain the chosen direction.
                self._begin_scope_config()
            except Exception as error:
                messagebox.showerror("Config scope", str(error), parent=self)
                return
        script = Path(self.script_var.get()).expanduser()
        if not script.is_file() or script.suffix.casefold() not in {".py", ".sh"}:
            messagebox.showerror("Script Runner", "Choose an existing .py or .sh script.", parent=self)
            return
        if script.suffix.casefold() == ".py":
            command = [sys.executable, str(script)]
        else:
            bash = self._bash_executable()
            if bash is None:
                messagebox.showerror("Script Runner", "Bash was not found. Install Git for Windows or make bash available in PATH.", parent=self)
                return
            command = [bash, self._script_argument(bash, script)]
        # The VISA session belongs to Tk's UI thread. Arming it from the
        # subprocess worker can stall before ``subprocess.run`` is reached on
        # an MSO6, leaving Config scope at "Arming..." and never issuing the
        # selected BMC command. Arm first, then launch the worker.
        initial_scope_output = ""
        if configure_scope:
            initial_scope_output += (
                "[Config flow v3] Single -> BMC script exit 0 -> SAVE/Acquire=0 -> "
                "clipping -> VDD/TOP -> common V/div.\n"
            )
        # ``script_environment`` reads Tk variables owned by the UI thread
        # (including the BMC Console values).  Calling it in the background
        # worker can deadlock Tk before ``subprocess.run`` is reached.  Resolve
        # the immutable environment while still on the UI thread instead.
        environment = os.environ.copy()
        if self._script_environment is not None:
            try:
                environment.update(self._script_environment())
            except Exception as error:
                messagebox.showerror("Script Runner", f"Cannot read script environment: {error}", parent=self)
                return
        self._running = True
        self.run_button.configure(state="disabled")
        self.config_scope_button.configure(state="disabled")
        self.trigger_scope_button.configure(state="disabled")
        self.status_var.set(f"Running {script.name}{' and configuring scope' if configure_scope else ''}…")
        self._append_output(f"\n$ {script}\n{initial_scope_output}[Script] Starting confirmed script...\n")
        threading.Thread(target=self._run_worker,
                         args=(command, script, configure_scope, trigger_scope, False, environment), daemon=True).start()

    def _run_worker(self, command: list[str], script: Path, configure_scope: bool,
                    trigger_scope: bool, scope_already_armed: bool = False,
                    environment: dict[str, str] | None = None) -> None:
        try:
            output = ""
            # Direct time/div fitting normally needs one initial capture plus
            # one final verification (and at most two clipping recoveries).
            # Do not permit the old 30-command search to monopolize the BMC.
            max_config_phases = 6
            # A selected I²C endpoint / scope label tells bmc_i2cget.py which
            # Linux I²C adapter is actually under the probes.  Build it once
            # for all attempts so every Single acquisition sees the same bus.
            environment = dict(environment) if environment is not None else os.environ.copy()
            def arm_scope() -> str:
                if self._trigger_scope is None:
                    raise RuntimeError("Scope trigger control is unavailable.")
                return self._trigger_scope()

            def fit_scope() -> str:
                if self._configure_scope is None:
                    raise RuntimeError("Scope configuration is unavailable.")
                return self._configure_scope()
            if command[-1].casefold().endswith("bmc_i2cget.py"):
                output += ("[I²C] BMC {host}; bus {bus}; address {address}; register {register}\n".format(
                    host=environment.get("HWVT_BMC_HOST", "10.39.63.106"),
                    bus=environment.get("HWVT_I2C_BUS", "0x9"),
                    address=environment.get("HWVT_I2C_ADDRESS", "0x20"),
                    register=environment.get("HWVT_I2C_REGISTER", "0x0"),
                ))
            if trigger_scope and not scope_already_armed and self._trigger_scope is not None:
                self.after(0, self.status_var.set, "Arming scope for one Single capture…")
                try:
                    output += "[Scope] " + arm_scope() + "\n"
                    self.after(0, self.status_var.set, "Scope armed. Running confirmed script...")
                except Exception as error:
                    self.after(0, self._run_finished, None,
                               f"Scope Single trigger failed; script was not run: {error}\n",
                               configure_scope)
                    return
            # This marker is emitted only after Windows has created the child
            # process. Config Scope must not inspect clipping before this BMC
            # script invocation exits successfully.
            process = subprocess.Popen(
                command, cwd=str(script.parent), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", env=environment,
            )
            self.after(0, self._append_output,
                       f"[Script] Process PID {process.pid} launched; waiting for BMC command completion...\n")
            self.after(0, self.status_var.set, "BMC script is running; waiting for its exit status...")
            try:
                stdout, stderr = process.communicate(timeout=120)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate()
                raise subprocess.TimeoutExpired(command, 120, output=stdout, stderr=stderr)
            completed = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
            output += (completed.stdout or "") + (completed.stderr or "")
            return_code = completed.returncode
            self.after(0, self._append_output,
                       f"[Script] Process PID {process.pid} exited with code {return_code}.\n")
            if return_code == 0 and configure_scope and self._configure_scope is not None:
                # One deterministic transaction replaces the former nested
                # retry/verification branches.  A scale change is never the
                # terminal action: it always causes another identical
                # Single-triggered BMC transaction before the next phase.
                try:
                    for phase in range(1, max_config_phases + 1):
                        self.after(0, self.status_var.set,
                                   f"Config scope phase {phase}/{max_config_phases}: validating captured waveform...")
                        try:
                            configured_text = fit_scope()
                            output += f"\n[Scope phase {phase}/{max_config_phases}] {configured_text}\n"
                            needs_recapture = bool(self._scope_needs_recapture and self._scope_needs_recapture())
                        except Exception as error:
                            if "no captured waveform" not in str(error).casefold():
                                raise
                            output += f"\n[Scope phase {phase}/{max_config_phases}] {error}\n"
                            needs_recapture = True
                        if not needs_recapture:
                            self.after(0, self._append_output,
                                       "[Scope] Fast config applied final voltage/div and time/div from the captured frame.\n")
                            self.after(0, self._run_finished, 0, output, configure_scope)
                            return
                        if phase == max_config_phases:
                            raise RuntimeError(
                                f"Config scope did not converge after {max_config_phases} direct-fit trigger-and-script phases.")
                        self.after(0, self.status_var.set,
                                   f"Config scope phase {phase}/{max_config_phases} changed display; triggering and re-running script...")
                        output += "[Scope] " + arm_scope() + "\n"
                        retry_capture = subprocess.run(
                            command, cwd=str(script.parent), capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=120, env=environment,
                        )
                        output += f"\n[Script re-run for Config scope phase {phase}/{max_config_phases}]\n"
                        output += (retry_capture.stdout or "") + (retry_capture.stderr or "")
                        if retry_capture.returncode != 0:
                            self.after(0, self._run_finished, retry_capture.returncode, output, configure_scope)
                            return
                except Exception as error:
                    self.after(0, self._run_finished, None,
                               output + f"\nScope configuration failed: {error}\n", configure_scope)
                    return
            if return_code == 0 and configure_scope and self._configure_scope is not None:
                self.after(0, self._append_output,
                           "[Scope] BMC script completed; waiting for a new Single capture before any clipping check.\n")
                self.after(0, self.status_var.set, "Script completed. Reading latest scope frame and configuring display…")
                # Give the triggered acquisition a short chance to settle
                # before reading the frame that the BMC transaction created.
                time.sleep(.15)
                try:
                    try:
                        configured_text = fit_scope()
                    except Exception as first_config_error:
                        # A Single acquisition can still be settling when a
                        # short BMC script returns.  Re-arm and execute the
                        # confirmed script once more before declaring Config
                        # scope failed; this is also the recovery path for a
                        # missed first trigger.
                        if "no captured waveform" not in str(first_config_error).casefold() or self._trigger_scope is None:
                            raise
                        self.after(0, self._append_output,
                                   f"[Scope] {first_config_error} Re-triggering and running the same BMC script.\n")
                        configured_text = None
                        # Reissue the exact confirmed command with common
                        # time/div and voltage/div trials. Trigger settings
                        # are deliberately preserved throughout this search.
                        for capture_attempt in range(2, 31):
                            output += f"\n[Scope] Capture not received; display retry {capture_attempt}/30.\n"
                            if self._prepare_scope_retry is not None:
                                output += "[Scope] " + self._prepare_scope_retry() + "\n"
                            output += "[Scope] " + arm_scope() + "\n"
                            retry_capture = subprocess.run(
                                command, cwd=str(script.parent), capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=120, env=environment,
                            )
                            output += "\n[Script retry for scope capture]\n"
                            output += (retry_capture.stdout or "") + (retry_capture.stderr or "")
                            if retry_capture.returncode != 0:
                                self.after(0, self._run_finished, retry_capture.returncode, output, configure_scope)
                                return
                            time.sleep(.25)
                            try:
                                configured_text = fit_scope()
                                break
                            except Exception as retry_error:
                                if "no captured waveform" not in str(retry_error).casefold():
                                    raise
                        if configured_text is None:
                            raise RuntimeError("Scope has no captured waveform after 30 trigger-and-command attempts.")
                    output += "\n" + configured_text + "\n"
                    self.after(0, self.status_var.set, "Scope configured. Running the script again on the new display…")
                    # Trigger one more transaction only after the display is
                    # fitted, so the scope visibly presents a fresh frame in
                    # the finalized I²C layout.
                    if self._trigger_scope is None:
                        raise RuntimeError("Scope trigger control is unavailable after configuration.")
                    output += "[Scope] " + arm_scope() + "\n"
                    # The final script invocation must create a new frame with
                    # the display settings just calculated from the first one.
                    rerun = subprocess.run(
                        command, cwd=str(script.parent), capture_output=True,
                        text=True, encoding="utf-8", errors="replace", timeout=120, env=environment,
                    )
                    output += "\n[Script re-run after scope configuration]\n"
                    output += (rerun.stdout or "") + (rerun.stderr or "")
                    return_code = rerun.returncode
                    # Validate the new capture, not merely the first frame
                    # used to choose time/div.  If traffic duration changed or
                    # the first scale was far too large/small, refit and make
                    # exactly one corrective Single-triggered transaction.
                    if return_code == 0 and self._scope_needs_recapture is not None:
                        time.sleep(.15)
                        output += "\n[Scope verification]\n" + fit_scope() + "\n"
                        if self._scope_needs_recapture():
                            self.after(0, self.status_var.set,
                                       "Correcting time/div and verifying one more captured frame…")
                            output += "[Scope] Time/div changed; arming a verification capture.\n"
                            output += "[Scope] " + arm_scope() + "\n"
                            corrected = subprocess.run(
                                command, cwd=str(script.parent), capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=120, env=environment,
                            )
                            output += "\n[Script re-run after time/div correction]\n"
                            output += (corrected.stdout or "") + (corrected.stderr or "")
                            return_code = corrected.returncode
                    # Continue fitting from the waveform generated after the
                    # first correction.  This bounded loop handles both a
                    # too-wide/too-narrow time view and clipped/tiny voltage
                    # view without relying on VDD, frequency or labels.
                    if return_code == 0 and self._scope_needs_recapture is not None:
                        for adjustment in range(2, 31):
                            time.sleep(.15)
                            output += f"\n[Scope verification {adjustment}/30]\n" + fit_scope() + "\n"
                            if not self._scope_needs_recapture():
                                break
                            self.after(0, self.status_var.set,
                                       "Correcting time/div or voltage/div from the captured frameâ€¦")
                            output += "[Scope] Display changed; arming a verification capture.\n"
                            output += "[Scope] " + arm_scope() + "\n"
                            corrected = subprocess.run(
                                command, cwd=str(script.parent), capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=120, env=environment,
                            )
                            output += "\n[Script re-run after display correction]\n"
                            output += (corrected.stdout or "") + (corrected.stderr or "")
                            return_code = corrected.returncode
                            if return_code != 0:
                                break
                except Exception as error:
                    return_code = None
                    if "no captured waveform" in str(error).casefold():
                        output += (
                            "\nScope configuration stopped after command-based trigger search: no Single capture was received. "
                            "The BMC command completed, but its I²C bus/address does not appear to match "
                            "the SCL/SDA probes. Check the [I²C] mapping printed above.\n"
                        )
                    else:
                        output += f"\nScope configuration failed: {error}\n"
            self.after(0, self._run_finished, return_code, output, configure_scope)
        except subprocess.TimeoutExpired:
            self.after(0, self._run_finished, None, "Script timed out after 120 seconds.\n", configure_scope)
        except Exception as error:
            self.after(0, self._run_finished, None, f"Cannot run script: {error}\n", configure_scope)

    def _run_finished(self, return_code: int | None, output: str, configured_scope: bool = False) -> None:
        if not self.winfo_exists():
            return
        if output:
            self._append_output(output if output.endswith("\n") else output + "\n")
        self._running = False
        self.run_button.configure(state="normal")
        self.refresh_scope_state()
        if return_code == 0 and configured_scope:
            self.status_var.set("Script completed and scope display configured.")
        elif return_code == 0:
            self.status_var.set("Script completed successfully.")
        elif return_code is None:
            self.status_var.set("Script could not be completed. See output for details.")
        else:
            self.status_var.set(f"Script failed (exit code {return_code}). See output for details.")
