from ..core.dependencies import *
from ..core.models import *
from functools import cached_property, wraps


def _scope_transaction(method):
    """Keep commands that change shared SCPI state in one transaction."""
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self.io_lock:
            return method(self, *args, **kwargs)
    return locked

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

    def _binary_block(self, include_header: bool = False, *, strict: bool = False) -> bytes:
        self._recv(2)
        if self._buffer[0] != ord("#"):
            if strict:
                self._line()
                raise ValueError("Scope returned a non-binary waveform response.")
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
            payload = self._binary_block(strict=True)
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


class TekMSO64:
    """Small, testable VISA wrapper using the MSO6 waveform preamble."""

    supports_hardcopy = True
    is_live_scope = True
    _SCREEN_CURSOR = "DISPlay:WAVEView1:CURSor:CURSor"

    def __init__(self, resource_name: str) -> None:
        self.io_lock = threading.RLock()
        self.resource_name = self._normalize_resource_name(resource_name)
        self.identity = ""
        self.physical_channels: tuple[str, ...] = ()
        self.capture_id: str | None = None
        self.capture_settings: dict[str, str] = {}
        self._arm_count = 0
        self.rm: pyvisa.ResourceManager | None = None
        self.scope: pyvisa.resources.MessageBasedResource | None = None
        self.backend_name = ""
        self.last_waveform_load_seconds: dict[str, float] = {}
        self.i2c_display_needs_recapture = False
        # Fast Config uses direct display fitting, rather than trial stepping.
        # A final Single-triggered BMC frame is still required after any
        # display change so STOP can be located and the final layout proved.
        self.i2c_fast_config_enabled = True
        self.i2c_trigger_source = "CH1"
        self._config_retry_index = 0
        self._i2c_voltage_config_fixed = False
        self._i2c_voltage_reference = 0.0
        self._i2c_time_direction: int | None = None
        self._i2c_clipping_attempts: dict[str, int] = {}
        # The MSO6 acquisition counter is not reliable for retained
        # Single/Stop records.  Cache a successful 16-point CURVE probe only
        # for the immediate following full-record transfers.
        self._capture_probe_at = 0.0
        self._capture_probe_result: bool | None = None

    @staticmethod
    def _normalize_resource_name(value: str) -> str:
        """Accept a scope IP/host while retaining advanced VISA input support."""
        value = value.strip()
        if not value:
            raise ValueError("Enter the MSO64 IP address, for example 10.39.64.100.")
        # A complete resource (TCPIP, USB, GPIB, etc.) remains an escape hatch
        # for advanced users.  The normal UI workflow needs only an IP address.
        if "::" in value or re.match(r"^(?:TCPIP|USB|GPIB|ASRL)", value, re.IGNORECASE):
            return value
        return f"TCPIP0::{value}::inst0::INSTR"

    @staticmethod
    def model_from_identity(identity: str) -> str:
        fields = identity.split(",")
        return fields[1].strip().upper() if len(fields) > 1 else ""

    @classmethod
    def channels_from_identity(cls, identity: str) -> tuple[str, ...]:
        model = cls.model_from_identity(identity)
        declared = {"MSO44": 4, "MSO46": 6, "MSO54": 4, "MSO56": 6, "MSO58": 8,
                    "MSO64": 4, "MSO66": 6, "MSO68": 8}
        count = declared.get(model.removesuffix("B"))
        if count is None:
            raise ValueError(f"Cannot determine the physical channels for scope model {model or 'Unknown'}. Reconnect to retry.")
        return tuple(f"CH{number}" for number in range(1, min(count, 8) + 1))

    def available_channels(self) -> list[str]:
        return list(self.physical_channels)

    @_scope_transaction
    def connect(self) -> str:
        """Connect over TCP/IP directly, then fall back to the vendor runtime.

        A partially installed NI-/TekVISA runtime commonly leaves visa32.dll or
        visa64.dll in System32 but cannot load its dependent DLLs.  In that
        situation PyVISA's default IVI backend fails before it reaches the
        oscilloscope.  PyVISA-py can still communicate with a Tek scope over
        a TCPIP INSTR (VXI-11) resource, so use it as a safe automatic fallback.
        """
        self.close()
        failures: list[str] = []
        vxi11_link_rejected = False
        # ``None`` preserves normal NI-VISA/TekVISA operation.  ``@py`` is
        # deliberately second: it is intended only for TCP/IP instruments and
        # does not replace USB/GPIB support offered by a vendor VISA runtime.
        is_tcpip = self.resource_name.upper().startswith("TCPIP")
        backends = (("@py", "PyVISA-py TCP/IP"), (None, "NI-VISA / TekVISA")) if is_tcpip else (
            (None, "NI-VISA / TekVISA"), ("@py", "PyVISA-py TCP/IP"))
        for backend, label in backends:
            # Once the scope explicitly rejects the VXI-11 RPC create-link
            # request, NI/TekVISA would use that same service and cannot add
            # value. Go directly to the independent raw-SCPI fallback.
            if backend is None and vxi11_link_rejected:
                failures.append("NI-VISA / TekVISA: skipped after VXI-11 link rejection")
                continue
            # MSO6 VXI-11 occasionally drops the first link immediately
            # after another client has released it (WinError 10054 / RPC link
            # errors).  Retrying the TCP/IP backend a few times avoids making
            # the operator manually reconnect for a short scope-side cleanup.
            attempts = 3 if backend == "@py" and is_tcpip else 1
            for attempt in range(1, attempts + 1):
                manager: pyvisa.ResourceManager | None = None
                scope: pyvisa.resources.MessageBasedResource | None = None
                try:
                    manager = pyvisa.ResourceManager(backend) if backend else pyvisa.ResourceManager()
                    scope = manager.open_resource(self.resource_name)
                    scope.timeout = SCOPE_TIMEOUT_MS
                    identity = str(scope.query("*IDN?")).strip()
                    channels = self.channels_from_identity(identity)
                    scope.write("HEADer OFF")
                    self.rm = manager
                    self.scope = scope
                    self.backend_name = label
                    self.identity, self.physical_channels = identity, channels
                    return identity
                except Exception as error:
                    suffix = f" (attempt {attempt}/{attempts})" if attempts > 1 else ""
                    failures.append(f"{label}{suffix}: {error}")
                    if scope is not None:
                        try:
                            scope.close()
                        except Exception:
                            pass
                    if manager is not None:
                        try:
                            manager.close()
                        except Exception:
                            pass
                    if backend == "@py" and "creating link" in str(error).casefold():
                        vxi11_link_rejected = True
                        break
                    if attempt < attempts:
                        # Let the scope's RPC/VXI service release a stale
                        # link before asking it for a new one.
                        time.sleep(.75)

        # The MSO64B has a separate raw-SCPI service on TCP/4000.  It remains
        # usable when the VXI-11 RPC service returns ``error creating link:3``
        # and this workstation has no vendor VISA runtime.  Use it only after
        # the normal VISA paths, so installations with working VISA preserve
        # their preferred native transport.
        if is_tcpip:
            parts = self.resource_name.split("::")
            host = parts[1].strip() if len(parts) > 1 else ""
            if host:
                raw_scope = None
                try:
                    raw_scope = RawSocketScpi(host)
                    identity = raw_scope.query("*IDN?")
                    channels = self.channels_from_identity(identity)
                    raw_scope.write("HEADer OFF")
                    self.scope = raw_scope  # type: ignore[assignment]
                    self.rm = None
                    self.backend_name = "Raw SCPI socket (TCP 4000)"
                    self.identity, self.physical_channels = identity, channels
                    return identity
                except Exception as error:
                    if raw_scope is not None:
                        raw_scope.close()
                    failures.append(f"Raw SCPI socket TCP/4000: {error}")

        details = "\n\n".join(failures)
        scope_reset = any("10054" in failure or "creating link" in failure.lower()
                          for failure in failures)
        if is_tcpip and scope_reset:
            remediation = (
                "The scope is reachable on the network, but it is rejecting or resetting its "
                "VXI-11 remote-control session. This is a scope-side remote-I/O/service issue, "
                "not an IP-address or waveform-tool issue.\n\n"
                "On the scope, release any other remote VISA client and enable/restart VXI-11 "
                "remote control (or reboot the scope if its remote-I/O service is stuck). "
                "Installing NI-VISA alone will not resolve a scope reset."
            )
        else:
            remediation = (
                "The NI-VISA/TekVISA library on this PC could not be loaded. "
                "Install or repair the 64-bit NI-VISA Runtime or TekVISA, then restart this tool.\n\n"
                "For a LAN-connected MSO64, use a TCPIP resource such as "
                "TCPIP0::<scope-IP>::inst0::INSTR; the tool also tried the built-in "
                "PyVISA-py TCP/IP fallback automatically."
            )
        raise RuntimeError(
            "Cannot initialize a VISA connection.\n\n" + remediation + "\n\n"
            f"Connection attempts:\n{details}"
        )

    @_scope_transaction
    def close(self) -> None:
        if self.scope is not None:
            self.scope.close()
        if self.rm is not None:
            self.rm.close()
        self.scope = None
        self.rm = None
        self.backend_name = ""
        self.identity, self.physical_channels, self.capture_id = "", (), None
        self.capture_settings.clear()

    @_scope_transaction
    def reset_waveform_transfer(self) -> None:
        """Discard a stale VISA binary response before a user-triggered refresh.

        An interrupted ``CURVE?`` can leave a VXI-11 session with unread
        binary data.  Subsequent waveform commands on that *same* connection
        then time out, whereas a new connection works immediately.  Device
        clear affects only the remote-I/O buffer, never the captured trace or
        front-panel display.  It is best-effort because some VISA backends do
        not implement it for every TCP/IP transport.
        """
        self._capture_probe_at = 0.0
        self._capture_probe_result = None
        if self.scope is None:
            return
        try:
            self.scope.clear()
        except Exception as error:
            LOG.debug("Could not clear the scope waveform I/O buffer: %s", error)

    def _require_scope(self) -> pyvisa.resources.MessageBasedResource:
        if self.scope is None:
            raise RuntimeError("Oscilloscope is not connected.")
        return self.scope

    @_scope_transaction
    def prepare_i2c_capture(self, channels: Iterable[str], trigger_source: str,
                            settings: dict[str, float]) -> None:
        """Enable mapped inputs, apply the approved setup, and preserve readback."""
        scope = self._require_scope()
        channels = tuple(channels)
        unavailable = set(channels) - set(self.physical_channels)
        if unavailable:
            raise ValueError(f"Unavailable scope channels: {', '.join(sorted(unavailable))}.")
        scope.write("ACQuire:STATE STOP")
        commands = {
            "time_per_div_s": "HORizontal:MODE:SCAle",
            "record_length": "HORizontal:RECOrdlength",
            "sample_rate_hz": "HORizontal:MODE:SAMPLERate",
            "trigger_level_v": f"TRIGger:A:LEVel:{trigger_source}",
        }
        if {"time_per_div_s", "record_length", "sample_rate_hz"} & settings.keys():
            scope.write("HORizontal:MODE MANUAL")
        scope.write(f"TRIGger:A:EDGE:SOUrce {trigger_source}")
        for source in channels:
            scope.write(f"SELect:{source} ON")
            commands[f"{source}_volts_per_div"] = f"{source}:SCAle"
            if "probe_attenuation" in settings:
                commands[f"{source}_probe_attenuation"] = f"{source}:PROBEFunc:EXTAtten"
            commands[f"{source}_probe_gain"] = f"{source}:PROBe:GAIN"
        self.capture_settings = {}
        for name, command in commands.items():
            key = next((suffix for suffix in ("volts_per_div", "probe_attenuation")
                        if name.endswith("_" + suffix)), name)
            if key in settings:
                scope.write(f"{command} {settings[key]:.12g}")
        for name, command in commands.items():
            self.capture_settings[name] = str(scope.query(f"{command}?")).strip()
        self.capture_settings["trigger_source"] = str(scope.query("TRIGger:A:EDGE:SOURce?")).strip()

    @_scope_transaction
    def arm_single_trigger(self, *, trigger_source: str | None = None,
                           timeout_seconds: float = 5.0) -> str:
        """Confirm a fresh Single acquisition is waiting for a trigger."""
        self.capture_id = None
        self._capture_probe_at = 0.0
        self._capture_probe_result = None
        scope = self._require_scope()
        previous_timeout = scope.timeout
        deadline = time.monotonic() + timeout_seconds
        try:
            scope.timeout = 500
            scope.write("ACQuire:STATE STOP")
            if trigger_source is not None:
                if self.physical_channels and trigger_source not in self.physical_channels:
                    raise ValueError(f"Trigger source {trigger_source} is not available.")
                scope.write(f"TRIGger:A:EDGE:SOUrce {trigger_source}")
            scope.write("TRIGger:A:MODe NORMal")
            scope.write("ACQuire:MODe SAMple")
            scope.write("ACQuire:STOPAfter SEQuence")
            scope.write("ACQuire:STATE RUN")
            while time.monotonic() < deadline:
                state = str(scope.query("TRIGger:STATE?")).strip().upper()
                acquisition = str(scope.query("ACQuire:STATE?")).strip().upper()
                if state == "READY" and acquisition in {"1", "ON", "RUN", "RUNNING"}:
                    self._arm_count = int(scope.query("ACQuire:NUMACq?"))
                    self.capture_id = uuid.uuid4().hex
                    return "Armed: scope is ready for a new Single acquisition."
                time.sleep(.05)
            raise TimeoutError("Scope did not report Ready for a new Single acquisition.")
        except Exception:
            try:
                scope.write("ACQuire:STATE STOP")
            except Exception:
                LOG.warning("Could not stop the scope after arm failed.", exc_info=True)
            raise
        finally:
            scope.timeout = previous_timeout

    @_scope_transaction
    def verify_ready_for_board(self) -> None:
        if self.capture_id is None:
            raise RuntimeError("No pending I2C acquisition.")
        scope = self._require_scope()
        previous_timeout = scope.timeout
        try:
            scope.timeout = 500
            state = str(scope.query("TRIGger:STATE?")).strip().upper()
            acquisition = str(scope.query("ACQuire:STATE?")).strip().upper()
            count = int(scope.query("ACQuire:NUMACq?"))
            if state != "READY" or acquisition not in {"1", "ON", "RUN", "RUNNING"} or count != self._arm_count:
                raise RuntimeError("Scope was triggered or stopped before the board command. Arm again.")
        finally:
            scope.timeout = previous_timeout

    @_scope_transaction
    def wait_for_capture(self, cancel: threading.Event, timeout_seconds: float = 15.0) -> str:
        """Wait for the armed acquisition to reach a stopped, saved record."""
        capture_id = self.capture_id
        if capture_id is None:
            raise RuntimeError("Arm the scope before measuring a new I2C acquisition.")
        scope = self._require_scope()
        previous_timeout = scope.timeout
        deadline = time.monotonic() + timeout_seconds
        try:
            scope.timeout = 500
            while not cancel.is_set() and time.monotonic() < deadline:
                state = str(scope.query("TRIGger:STATE?")).strip().upper()
                acquisition = str(scope.query("ACQuire:STATE?")).strip().upper()
                if state.startswith("SAV") and acquisition in {"0", "OFF", "STOP", "STOPPED"}:
                    count = int(scope.query("ACQuire:NUMACq?"))
                    if count > self._arm_count:
                        self.capture_settings["acquisition_count"] = str(count)
                        return capture_id
                    raise RuntimeError("Scope stopped without confirming a new acquisition.")
                time.sleep(.05)
            reason = "Capture stopped." if cancel.is_set() else "Timed out waiting for a new scope acquisition."
            raise TimeoutError(reason)
        except Exception:
            self.capture_id = None
            try:
                scope.write("ACQuire:STATE STOP")
            except Exception:
                LOG.warning("Could not stop the scope after capture failed.", exc_info=True)
            raise
        finally:
            scope.timeout = previous_timeout

    @_scope_transaction
    def stop_pending_capture(self) -> None:
        self.capture_id = None
        if self.scope is not None:
            self.scope.write("ACQuire:STATE STOP")

    @_scope_transaction
    def verify_saved_capture(self, capture_id: str) -> None:
        scope = self._require_scope()
        state = str(scope.query("TRIGger:STATE?")).strip().upper()
        acquisition = str(scope.query("ACQuire:STATE?")).strip().upper()
        count = str(scope.query("ACQuire:NUMACq?")).strip()
        if (self.capture_id != capture_id or state != "SAVE"
                or acquisition not in {"0", "OFF", "STOP", "STOPPED"}
                or count != self.capture_settings.get("acquisition_count")):
            raise RuntimeError("Scope acquisition changed while downloading mapped channels.")

    @_scope_transaction
    def read_timing_capture_settings(self, channels: list[str]) -> dict[str, str]:
        """Read DTA inputs from the scope with the acquisition stopped."""
        scope = self._require_scope()
        previous_timeout = scope.timeout
        settings = {"model": self.model_from_identity(self.identity)}
        commands = {"acquisition_mode": "ACQuire:MODe?", "sample_rate_hz": "HORizontal:MODE:SAMPLERate?"}
        for source in channels:
            for field, command in {
                "volts_per_div": "SCAle", "bandwidth_hz": "BANdwidth", "termination_ohm": "TERmination",
                "probe_gain": "PROBe:GAIN", "probe_units": "PROBe:UNIts", "external_gain": "PROBEFunc:EXTAtten",
                "external_units": "PROBEFunc:EXTUnits:STATE",
            }.items():
                commands[f"{source}_{field}"] = f"{source}:{command}?"
        try:
            scope.timeout = 700
            for name, command in commands.items():
                settings[name] = str(scope.query(command)).strip()
        except (OSError, pyvisa.errors.VisaIOError) as error:
            settings["error"] = f"Could not read capture setting {name}."
            LOG.debug("Timing uncertainty metadata unavailable: %s", error)
            try:
                scope.clear()
            except (OSError, pyvisa.errors.VisaIOError):
                LOG.debug("Could not clear the scope I/O buffer after reading timing settings.", exc_info=True)
        finally:
            scope.timeout = previous_timeout
        return settings

    def _ensure_trigger_visible(self, source: str, level: float) -> None:
        """Keep a configured trigger level inside the displayed graticule."""
        scope = self._require_scope()
        try:
            scale = float(scope.query(f"{source}:SCAle?"))
            position = float(scope.query(f"{source}:POSition?"))
            try:
                offset = float(scope.query(f"{source}:OFFSet?"))
            except Exception:
                offset = 0.0
            if scale <= 0:
                return
            # Channel POSITION is the displayed offset in divisions; a
            # ground-referenced signal at ``level`` lies this many divisions
            # away from OFFSET. Leave a half-division safety margin.
            trigger_division = position + (level - offset) / scale
            if -4.5 <= trigger_division <= 4.5:
                return
            desired_division = min(3.5, max(-3.5, trigger_division))
            new_position = desired_division - (level - offset) / scale
            scope.write(f"{source}:POSition {new_position:.12g}")
        except Exception as error:
            # Do not block a capture merely because one firmware rejects a
            # display-position query; acquisition itself remains valid.
            LOG.debug("Could not verify trigger visibility for %s: %s", source, error)

    def _ensure_trigger_time_visible(self) -> None:
        """Keep the trigger time marker two divisions inside the screen."""
        scope = self._require_scope()
        try:
            scope.write("HORizontal:DELay:MODe 0")
            scope.write("HORizontal:POSition 20")
            scope.write("HORizontal:DELay:POSition 20")
        except Exception as error:
            LOG.debug("Could not keep the trigger time marker visible: %s", error)

    @_scope_transaction
    def begin_i2c_config_session(self) -> None:
        """Forget a completed/aborted fit before a new Config Scope click."""
        self._config_retry_index = 0
        self._i2c_voltage_config_fixed = False
        self._i2c_voltage_reference = 0.0
        self._i2c_time_direction = None
        self._i2c_clipping_attempts = {}
        self.i2c_display_needs_recapture = False

    @_scope_transaction
    def advance_i2c_config_trial(self) -> str:
        """Re-arm after a missed capture without blind display oscillation."""
        # No captured waveform provides no evidence for changing either
        # vertical or horizontal scale. The former implementation alternated
        # narrow/wide trial scales here, independently of the Mean/Top rule;
        # that could fight the deterministic Config Scope loop forever.
        self.i2c_display_needs_recapture = True
        return "No captured waveform yet; retrying Single trigger with the current display scales."

        # Legacy blind trial code retained below temporarily for source
        # history; it is deliberately unreachable.
        scope = self._require_scope()
        current_time = float(scope.query("HORizontal:MODE:SCAle?"))
        current_voltages = {
            f"CH{channel}": float(scope.query(f"CH{channel}:SCAle?"))
            for channel in range(1, 5)
        }
        # A missing frame cannot prove clipping, but a slightly wider voltage
        # range is the safe first test. A smaller time window is the useful
        # first test when an I²C transaction occupies only a tiny fraction of
        # the screen. Subsequent probes alternate about the *read* baseline.
        # Offsets are relative to the value read on *this* retry. Together
        # they visit one step narrow, one step wide, two steps narrow, two
        # steps wide, ... around the original scale.
        time_offsets = (-1, 2, -3, 4, -5, 6, -7)
        voltage_offsets = (1, -2, 3, -4, 5, -6, 7)
        index = self._config_retry_index % len(time_offsets)
        time_scale = self._step_scope_scale(current_time, current_time, time_offsets[index])
        voltage_scales = {
            source: self._step_scope_scale(scale, scale, voltage_offsets[index])
            for source, scale in current_voltages.items()
        }
        self._config_retry_index += 1
        # Vary display geometry only. The configured edge source/type/slope
        # are intentionally left untouched while searching for a frame.
        scope.write("HORizontal:MODE MANUAL")
        scope.write(f"HORizontal:MODE:SCAle {time_scale:.12g}")
        self._ensure_trigger_time_visible()
        for source, voltage_scale in voltage_scales.items():
            scope.write(f"{source}:SCAle {voltage_scale:.12g}")
        self.i2c_display_needs_recapture = True
        voltages = ", ".join(f"{source} {value * 1e3:g} mV/div"
                             for source, value in voltage_scales.items())
        return (f"Trial display from current scale: {current_time * 1e6:g}->{time_scale * 1e6:g} us/div; "
                f"{voltages}; trigger source preserved.")

    @_scope_transaction
    def read_channel_labels(self) -> dict[str, str]:
        """Return the user-assigned Tektronix label for each analogue channel.

        Channel labels are metadata already present on the scope screen.  A
        missing/unsupported label must never turn an otherwise successful
        VISA connection into a failed connection, so each channel is queried
        independently with the short metadata timeout.
        """
        scope = self._require_scope()
        previous_timeout = scope.timeout
        labels: dict[str, str] = {}
        try:
            scope.timeout = min(int(previous_timeout or SCOPE_TIMEOUT_MS), SCOPE_CURSOR_TIMEOUT_MS)
            for source in self.physical_channels:
                try:
                    # This is the MSO6-series command which backs the label
                    # shown beside the trace in the scope's stacked display.
                    value = str(scope.query(f"{source}:LABel:NAME?")).strip().strip('"')
                except Exception as error:
                    LOG.debug("Cannot read the scope label for %s: %s", source, error)
                    continue
                if value and value.upper() not in {"NONE", "<NO LABEL>"}:
                    labels[source] = value
        finally:
            scope.timeout = previous_timeout
        return labels

    @_scope_transaction
    def set_channel_labels(self, labels: dict[str, str]) -> None:
        """Apply user-facing labels to the selected analogue channels.

        The short timeout keeps an unavailable scope from freezing the main
        window while Netlist Extractor is synchronising an I²C endpoint.
        """
        scope = self._require_scope()
        previous_timeout = scope.timeout
        try:
            scope.timeout = min(int(previous_timeout or SCOPE_TIMEOUT_MS), SCOPE_CURSOR_TIMEOUT_MS)
            for source, label in labels.items():
                channel = str(source).strip().upper()
                text = str(label).strip()
                if channel not in self.physical_channels or not text:
                    continue
                # SCPI double-quotes are escaped by doubling them.
                scope.write(f'{channel}:LABel:NAME "{text.replace(chr(34), chr(34) * 2)}"')
        finally:
            scope.timeout = previous_timeout

    @_scope_transaction
    def displayed_channels(self) -> list[str]:
        """Return analogue channels currently visible on the scope screen."""
        scope = self._require_scope()
        previous_timeout = scope.timeout
        try:
            scope.timeout = min(int(previous_timeout or SCOPE_TIMEOUT_MS), SCOPE_CURSOR_TIMEOUT_MS)
            displayed: list[str] = []
            for source in self.physical_channels:
                value = scope.query(f"SELect:{source}?").strip().upper()
                if value in {"1", "ON"}:
                    displayed.append(source)
            return displayed
        finally:
            scope.timeout = previous_timeout

    @_scope_transaction
    def snapshot_screen_state(self) -> dict[str, str]:
        """Read the display settings modified for a per-metric hardcopy."""
        scope = self._require_scope()
        previous_timeout = scope.timeout
        try:
            scope.timeout = min(previous_timeout, SCOPE_CURSOR_TIMEOUT_MS)
            state = {f"select_{source.lower()}": scope.query(f"SELect:{source}?").strip()
                     for source in self.physical_channels}
            queries = {
                "horizontal_mode": "HORizontal:MODE?",
                "horizontal_scale": "HORizontal:MODE:SCAle?",
                "horizontal_position": "HORizontal:POSition?",
                "delay_mode": "HORizontal:DELay:MODe?",
                "delay_time": "HORizontal:DELay:TIME?",
                "delay_position": "HORizontal:DELay:POSition?",
                "cursor_state": f"{self._SCREEN_CURSOR}:STATE?",
                "cursor_function": f"{self._SCREEN_CURSOR}:FUNCTION?",
                "cursor_mode": f"{self._SCREEN_CURSOR}:MODE?",
                "cursor_a_source": f"{self._SCREEN_CURSOR}:ASOURCE?",
                "cursor_b_source": f"{self._SCREEN_CURSOR}:BSOURCE?",
                "cursor_ax": f"{self._SCREEN_CURSOR}:SCREEN:AXPOSITION?",
                "cursor_bx": f"{self._SCREEN_CURSOR}:SCREEN:BXPOSITION?",
                "cursor_ay": f"{self._SCREEN_CURSOR}:SCREEN:AYPOSITION?",
                "cursor_by": f"{self._SCREEN_CURSOR}:SCREEN:BYPOSITION?",
                "cursor_wave_a": f"{self._SCREEN_CURSOR}:WAVEFORM:APOSITION?",
                "cursor_wave_b": f"{self._SCREEN_CURSOR}:WAVEFORM:BPOSITION?",
            }
            state.update({name: scope.query(command).strip() for name, command in queries.items()})
            return state
        finally:
            scope.timeout = previous_timeout

    @_scope_transaction
    def restore_screen_state(self, state: dict[str, str]) -> None:
        """Put the scope display back exactly as it was before a hardcopy."""
        if not state:
            return
        scope = self._require_scope()
        previous_timeout = scope.timeout
        try:
            scope.timeout = min(previous_timeout, SCOPE_CURSOR_TIMEOUT_MS)
            for source in self.physical_channels:
                visible = state.get(f"select_{source.lower()}") in {"1", "ON"}
                scope.write(f"SELect:{source} {'ON' if visible else 'OFF'}")
            # Restore view before cursor placement.  These commands are valid
            # in both AUTO and MANUAL horizontal operation on MSO64B.
            scope.write(f"HORizontal:MODE {state['horizontal_mode']}")
            scope.write(f"HORizontal:MODE:SCAle {state['horizontal_scale']}")
            scope.write(f"HORizontal:DELay:MODe {state['delay_mode']}")
            scope.write(f"HORizontal:DELay:TIME {state['delay_time']}")
            scope.write(f"HORizontal:DELay:POSition {state['delay_position']}")
            scope.write(f"HORizontal:POSition {state['horizontal_position']}")
            scope.write(f"{self._SCREEN_CURSOR}:FUNCTION {state['cursor_function']}")
            scope.write(f"{self._SCREEN_CURSOR}:MODE {state['cursor_mode']}")
            scope.write(f"{self._SCREEN_CURSOR}:ASOURCE {state['cursor_a_source']}")
            scope.write(f"{self._SCREEN_CURSOR}:BSOURCE {state['cursor_b_source']}")
            scope.write(f"{self._SCREEN_CURSOR}:SCREEN:AXPOSITION {state['cursor_ax']}")
            scope.write(f"{self._SCREEN_CURSOR}:SCREEN:BXPOSITION {state['cursor_bx']}")
            scope.write(f"{self._SCREEN_CURSOR}:SCREEN:AYPOSITION {state['cursor_ay']}")
            scope.write(f"{self._SCREEN_CURSOR}:SCREEN:BYPOSITION {state['cursor_by']}")
            scope.write(f"{self._SCREEN_CURSOR}:WAVEFORM:APOSITION {state['cursor_wave_a']}")
            scope.write(f"{self._SCREEN_CURSOR}:WAVEFORM:BPOSITION {state['cursor_wave_b']}")
            scope.write(f"{self._SCREEN_CURSOR}:STATE {state['cursor_state']}")
            scope.query("*OPC?")
        finally:
            scope.timeout = previous_timeout

    @_scope_transaction
    def has_captured_waveform(self, source: str = "CH1") -> bool:
        """Quickly distinguish a retained record from an empty acquisition.

        ``NUMACq`` is not reliable for retained MSO6 screen records, so this
        deliberately tests the record itself instead of its acquisition
        counter.  The 16-point ``CURVE?`` probe has a short timeout and is
        cached briefly, so a truly empty scope renders labelled lanes promptly
        and never starts a multi-megabyte transfer that would wait for the
        normal VISA timeout.
        """
        scope = self._require_scope()
        now = time.monotonic()
        # Cache only a confirmed record. A negative result can belong to the
        # instant before a newly armed Single capture, so it must be retried.
        if self._capture_probe_result is True and now - self._capture_probe_at < 5.0:
            return self._capture_probe_result
        previous_timeout = scope.timeout
        try:
            scope.timeout = min(int(previous_timeout or SCOPE_TIMEOUT_MS), 1000)
            # Read only the first 16 points from the currently retained record.
            # MSO64B firmware accepts the individual DATA commands used by
            # Tek's get_wav.py reference reliably; its compound DATA/CURVE
            # form can leave a VXI-11 request waiting despite a valid record.
            # These transfer settings do not affect the screen/display.
            channel = str(source).strip().upper()
            scope.write(f"DATA:SOURCE {channel}")
            scope.write("DATA:ENCDG SRIbinary")
            scope.write("DATA:WIDTH 1")
            scope.write("DATA:START 1")
            scope.write("DATA:STOP 16")
            sample = scope.query_binary_values(
                "CURVE?",
                datatype="b", is_big_endian=False, container=np.ndarray,
                # The MSO6 VXI-11 server may omit the optional LF after an
                # otherwise complete IEEE block.  The block length is already
                # in the header, so never wait for that optional byte.
                header_fmt="ieee", expect_termination=False,
            )
            result = bool(np.asarray(sample).size)
            LOG.debug("Scope retained-record probe=%s.", result)
        except Exception as error:
            # A probe timeout is the expected no-acquisition case.  Do not
            # allow it to delay the viewer's empty labelled-lane state.
            LOG.debug("Scope has no quickly readable captured waveform: %s", error)
            result = False
        finally:
            scope.timeout = previous_timeout
        self._capture_probe_at = now
        self._capture_probe_result = True if result else None
        return result

    @_scope_transaction
    def read_waveform(self, source: str, *, reduced_transfer: bool = False) -> Waveform:
        """Fetch the complete acquired record and convert it with WFMOutpre.

        The MSO64 defaults remote waveform transfers to a reduced record.
        That may contain only the first portion/decimation of what is visible
        on the scope.  Request FULL resolution and the instrument's current
        horizontal record length so the viewer has the same complete time span
        as the captured acquisition. ``reduced_transfer`` is reserved for
        Config scope only: it requests the scope's display-reduced transfer
        record, sufficient for fitting a frame without downloading millions
        of samples. The scope is always restored to FULL afterward.
        """
        scope = self._require_scope()
        source = source.upper()
        if self.physical_channels and source not in self.physical_channels:
            raise ValueError(f"{source} is not a physical channel of the connected scope.")
        if not self.has_captured_waveform(source):
            raise RuntimeError("Scope has no captured waveform.")
        started = time.perf_counter()
        previous_chunk_size = scope.chunk_size
        stage = "waveform setup"
        try:
            # Full records are several MiB.  A multi-megabyte VISA buffer
            # avoids hundreds of small socket reads while retaining every
            # single sample returned by CURVE?.
            scope.chunk_size = max(previous_chunk_size, SCOPE_TRANSFER_CHUNK_BYTES)
            # Keep the well-proven MSO64B transfer sequence from get_wav.py.
            # In particular, this firmware can time out after a compound
            # DATA/CURVE command although every individual command succeeds.
            scope.write(f"DATA:SOURCE {source}")
            scope.write("DATA:ENCDG SRIbinary")
            scope.write("DATA:WIDTH 1")
            scope.write("DATA:RESOLUTION REDUced" if reduced_transfer else "DATA:RESOLUTION FULL")
            scope.write("DATA:START 1")
            stage = "record-length query"
            # The short capture probe intentionally leaves DATA:STOP at 16.
            # WFMOutpre:NR_Pt? mirrors that transfer window, so it would
            # silently reduce a later full download to 16 samples.  Horizontal
            # record length is independent of DATA:START/STOP and restores the
            # complete record below.
            count = int(float(scope.query("HORizontal:RECOrdlength?")))
            if count < 3:
                raise RuntimeError(f"Scope returned an invalid record length: {count}")
            scope.write(f"DATA:STOP {count}")
            # WFMOutpre? contains all conversion values needed below.  It
            # replaces the former seven individual X/Y preamble queries.
            stage = "waveform preamble"
            preamble = scope.query("WFMOutpre?")
            xinc, xzero, pt_off, ymult, yzero, yoff = self._parse_wfmoutpre(preamble)
            stage = "CURVE binary block"
            raw = np.asarray(scope.query_binary_values(
                "CURVE?",
                datatype="b", is_big_endian=False, container=np.ndarray,
                header_fmt="ieee", expect_termination=False,
            ))
            if raw.ndim != 1 or raw.size < 3 or (not reduced_transfer and raw.size != count):
                raise ValueError(f"{source}: expected {count} samples, received {raw.size}.")
            if not all(math.isfinite(value) for value in (xinc, xzero, pt_off, ymult, yzero, yoff)) or xinc <= 0 or ymult == 0:
                raise ValueError(f"{source}: invalid waveform scale or timebase in preamble.")
        except Exception as error:
            LOG.warning("Waveform read for %s failed at %s: %s", source, stage, error)
            raise
        finally:
            # Never let a quick Config-scope transfer affect the viewer,
            # report, export, or the next normal full-resolution read.
            if reduced_transfer:
                try:
                    scope.write("DATA:RESOLUTION FULL")
                except Exception as error:
                    LOG.debug("Could not restore full waveform transfer resolution: %s", error)
            scope.chunk_size = previous_chunk_size
        axis = (-pt_off * xinc + xzero) + np.arange(raw.size) * xinc
        self.last_waveform_load_seconds[source.upper()] = time.perf_counter() - started
        volts = (raw.astype(float) - yoff) * ymult + yzero
        _validate_waveform(axis, volts, source)
        return Waveform(axis, volts, source, raw, preamble)

    @staticmethod
    def _parse_wfmoutpre(response: str) -> tuple[float, float, float, float, float, float]:
        """Read MSO6 waveform scale values from either supported preamble layout.

        Firmware builds differ in whether XUNIT/YUNIT and a few descriptive
        fields are emitted.  A fixed positional parse can therefore mistake
        the literal unit ``\"V\"`` for a numeric XZERO field after the scope
        has been reconfigured.  Locate the unit markers first, while retaining
        position-based fallbacks for older firmware.
        """
        fields = [item.strip() for item in str(response).strip().split(";")]

        def numeric_after(index: int) -> tuple[float, float, float] | None:
            values = fields[index + 1:index + 4]
            if len(values) != 3:
                return None
            try:
                return tuple(float(value.strip().strip('"')) for value in values)  # type: ignore[return-value]
            except ValueError:
                return None

        x_values = y_values = None
        for index, value in enumerate(fields):
            unit = value.strip().strip('"').casefold()
            if unit == "s" and x_values is None:
                x_values = numeric_after(index)
            elif unit == "v" and y_values is None:
                y_values = numeric_after(index)
        if x_values is not None and y_values is not None:
            # MSO6 WFMOutpre order is YMULT; YOFF; YZERO.  The conversion
            # itself remains (raw - YOFF) * YMULT + YZERO.  Treating the last
            # two fields as YZERO/YOFF shifts a 3.3 V waveform down by its
            # vertical offset (about 2 V on the current scope setup).
            ymult, yoff, yzero = y_values
            return (*x_values, ymult, yzero, yoff)

        # Older MSO6 preambles omit the explicit unit fields.  Preserve their
        # two known layouts as a fallback, but never silently coerce a unit.
        for x_indices, y_indices in (((11, 12, 13), (15, 16, 17)),
                                     ((9, 10, 11), (13, 14, 15))):
            try:
                xinc, xzero, pt_off = (float(fields[index].strip('"')) for index in x_indices)
                ymult, yoff, yzero = (float(fields[index].strip('"')) for index in y_indices)
            except (IndexError, ValueError):
                continue
            return xinc, xzero, pt_off, ymult, yzero, yoff
        raise RuntimeError("Scope returned an unsupported waveform preamble; expected numeric X/Y scale fields.")

    @staticmethod
    def _i2c_clock_properties(waveform: Waveform) -> tuple[tuple[float, float] | None, float | None]:
        """Return the SCL-active section and median active clock period."""
        volts = waveform.volts
        low, high = np.percentile(volts, (1.0, 99.0))
        if not np.isfinite(low) or not np.isfinite(high) or high - low < .05:
            return None, None
        state = volts >= (low + high) / 2
        crossings = np.flatnonzero(np.diff(state.astype(np.int8)) != 0)
        if crossings.size < 2:
            return None, None
        # The crossing itself lies between samples.  The half-sample offset
        # is inconsequential at a 2 Mpoint record but makes the intent clear.
        first, last = int(crossings[0]), int(crossings[-1] + 1)
        rising = crossings[state[crossings + 1]]
        periods = np.diff(waveform.time[rising]) if rising.size > 1 else np.array([])
        if periods.size:
            provisional = float(np.median(periods))
            normal_periods = periods[periods <= provisional * 2.5]
            period = float(np.median(normal_periods if normal_periods.size else periods))
        else:
            period = None
        return (float(waveform.time[first]), float(waveform.time[last])), period

    @classmethod
    def _i2c_clock_from_capture(cls, waveforms: dict[str, Waveform]) -> tuple[str, tuple[float, float], float | None]:
        """Find SCL from the captured transaction rather than channel labels."""
        candidates: list[tuple[float, str, tuple[float, float], float | None]] = []
        for source, waveform in waveforms.items():
            frame, period = cls._i2c_clock_properties(waveform)
            if frame is None:
                continue
            low, high = np.percentile(waveform.volts, (1.0, 99.0))
            state = waveform.volts >= (low + high) / 2
            crossings = np.flatnonzero(np.diff(state.astype(np.int8)) != 0)
            rising = crossings[state[crossings + 1]]
            regularity = 0.0
            if period and rising.size > 2:
                periods = np.diff(waveform.time[rising])
                near = periods[(periods >= period * .5) & (periods <= period * 1.5)]
                regularity = float(near.size) / max(1, periods.size)
            # A periodic clock train wins over sporadic data edges.
            candidates.append((float(rising.size) * (1.0 + 4.0 * regularity), source, frame, period))
        if candidates:
            _score, source, frame, period = max(candidates, key=lambda item: item[0])
            return source, frame, period
        first = next(iter(waveforms.values()))
        return "CH1", (float(first.time[0]), float(first.time[-1])), None

    @staticmethod
    def _next_scope_scale(required: float) -> float:
        """Round upward to a common 1-2-5 scope scale."""
        if required <= 0:
            return I2C_100KHZ_SCOPE_RULE["channel_scale"]
        exponent = int(math.floor(math.log10(required)))
        # Include the MSO6's 0.8/0.6-style vertical divisions. A 5.18 V
        # all-channel I²C window needs 0.8 V/div; omitting it forced 1 V/div.
        choices = (1.0, 2.0, 5.0, 6.0, 8.0)
        for power in range(exponent - 1, exponent + 3):
            for multiplier in choices:
                candidate = multiplier * (10.0 ** power)
                if candidate >= required * .999:
                    return candidate
        return required

    @staticmethod
    def _step_scope_scale(current: float, target: float, offset: int = 0) -> float:
        """Move one standard 1-2-5 scale step toward a target.

        ``offset`` is used only before a frame exists: positive means widen
        the view, negative means narrow it, both relative to the scale read
        from the scope rather than a hard-coded absolute preset.
        """
        current = max(float(current), 1e-15)
        target = max(float(target), 1e-15)
        low_exp = int(math.floor(math.log10(min(current, target)))) - 4
        high_exp = int(math.ceil(math.log10(max(current, target)))) + 4
        ladder = [factor * (10.0 ** exponent)
                  for exponent in range(low_exp, high_exp + 1)
                  for factor in (1.0, 2.0, 5.0, 6.0, 8.0)]
        current_index = min(range(len(ladder)), key=lambda index: abs(math.log(ladder[index] / current)))
        if offset:
            # The MSO can report application-specific scales such as 64 us.
            # Do not snap those to a distant 1-2-5 item first: take moderate
            # binary steps from the actual value the scope reported.
            if abs(math.log(ladder[current_index] / current)) > math.log(1.15):
                return current * (2.0 ** offset)
            return ladder[max(0, min(len(ladder) - 1, current_index + offset))]
        target_index = min(range(len(ladder)), key=lambda index: abs(math.log(ladder[index] / target)))
        if current_index == target_index:
            return ladder[current_index]
        return ladder[current_index + (1 if target_index > current_index else -1)]

    @classmethod
    def _i2c_vertical_settings(cls, waveform: Waveform, source: str) -> tuple[float, float, float]:
        """Return scale, position, and logic-high level with overshoot margin."""
        volts = waveform.volts
        low, high = (float(value) for value in np.percentile(volts, (1.0, 99.0)))
        outer_low, outer_high = (float(value) for value in np.percentile(volts, (.05, 99.95)))
        swing = max(high - low, .05)
        baseline_scale = float(I2C_100KHZ_SCOPE_RULE["channel_scale"])
        # Preserve the known-good 3.3 V layout, including the deliberate
        # headroom above/below the rails for overshoot and undershoot.
        if 2.5 <= swing <= 3.9 and outer_low >= -.60 and outer_high <= 3.90:
            scale = baseline_scale
        else:
            # Reserve approximately one division above and below the observed
            # outer envelope.  This makes overshoot/undershoot visible after
            # auto configuration instead of fitting only the nominal rails.
            margin = max(.15, swing * .20)
            required = max((outer_high - outer_low + 2 * margin) / 6.0,
                           baseline_scale * max(swing / 3.3, .5))
            scale = cls._next_scope_scale(required)
        # POSITION is expressed in screen divisions, not volts.  Preserve
        # each lane's known-good position irrespective of the selected scale:
        # this keeps a lower rail region for undershoot and an upper region
        # for overshoot at every VDD.
        position = float(I2C_100KHZ_SCOPE_RULE["channel_positions"][source])
        return scale, position, high

    @staticmethod
    def _i2c_time_scale(frame_span: float | None, clock_period: float | None) -> float:
        """Choose time/div from both active SCL frequency and frame duration."""
        baseline = float(I2C_100KHZ_SCOPE_RULE["time_per_div"])
        # 64 µs/div at 100 kHz becomes 16 µs/div at 400 kHz, 6.4 µs/div at
        # 1 MHz, etc.  This maintains a comparable number of clock cycles on
        # the display without assuming a fixed I²C operating mode.
        period_reference = 10e-6
        frequency_based = baseline * (clock_period / period_reference) if clock_period else baseline
        frame_based = frame_span * 1.35 / 10 if frame_span and frame_span > 0 else 0.0
        return max(frequency_based, frame_based)

    def _scope_measurement_value(self, slot: int, measurement: str, source: str,
                                 *, positive_only: bool = True) -> float | None:
        """Read one settled MSO6 measurement, returning ``None`` when invalid.

        The MSO6 applies a new ``MEASn:SOURCE1`` asynchronously.  Its first
        response after changing from (for example) CH1 to CH2 is often the
        ``9.91E+37`` sentinel, despite the already-saved acquisition being
        perfectly valid.  Treating that one response as final made Config
        Scope complete the clipping step but skip the common V/div fit.
        """
        scope = self._require_scope()
        try:
            scope.write(f"MEASUrement:MEAS{slot}:TYPe {measurement}")
            scope.write(f"MEASUrement:MEAS{slot}:SOURCE1 {source}")
            deadline = time.monotonic() + .75
            while True:
                value = float(scope.query(f"MEASUrement:MEAS{slot}:RESUlts:CURRent:MEAN?"))
                valid = math.isfinite(value) and abs(value) < 1e30
                if valid and (value > 0 if positive_only else True):
                    return value
                if time.monotonic() >= deadline:
                    return None
                # The attached MSO64B typically needs about 250 ms after a
                # source change.  Polling keeps a fast-ready measurement fast
                # while giving every I²C lane the same chance to settle.
                time.sleep(.05)
        except Exception as error:
            LOG.debug("Scope %s measurement on %s is unavailable: %s", measurement, source, error)
            return None

    @staticmethod
    def _stop_time_from_waveforms(waveforms: dict[str, Waveform], scl_source: str) -> float | None:
        """Find a completed I²C STOP, never a data edge inside a frame.

        A valid STOP is SDA low-to-high during SCL high *after the final
        clock edge*, followed by an idle-high interval.  Merely checking the
        SCL level at the SDA edge is insufficient: sample skew can make an
        ordinary data transition look like it occurred during SCL high.
        """
        scl = waveforms.get(scl_source)
        if scl is None or scl.time.size < 4:
            return None
        low, high = np.percentile(scl.volts, (5, 95))
        if high - low < .05:
            return None
        scl_high = scl.volts >= (low + high) / 2
        scl_edges = np.flatnonzero(np.diff(scl_high.astype(np.int8)) != 0) + 1
        scl_rises = scl_edges[scl_high[scl_edges]]
        if scl_rises.size < 2:
            return None
        periods = np.diff(scl.time[scl_rises])
        period = float(np.median(periods[periods > 0])) if np.any(periods > 0) else 0.0
        if period <= 0:
            return None
        # Require more than one complete bit period of stable SCL high after
        # STOP. This both proves bus-idle and prevents a partial last clock in
        # a too-small time window from being mistaken for a complete frame.
        idle_duration = period * 1.25
        dt = float(np.median(np.diff(scl.time)))
        idle_points = max(2, int(math.ceil(idle_duration / max(dt, 1e-15))))
        stops: list[float] = []
        for source, data in waveforms.items():
            if source == scl_source or data.time.size != scl.time.size:
                continue
            d_low, d_high = np.percentile(data.volts, (5, 95))
            if d_high - d_low < .05:
                continue
            state = data.volts >= (d_low + d_high) / 2
            rises = np.flatnonzero((~state[:-1]) & state[1:]) + 1
            for rise in rises:
                # The edge itself must be inside SCL-high, enough captured
                # time must remain, and SCL must stay high with no later
                # edge. Any following SCL edge identifies this as a normal
                # in-frame data/ACK transition rather than STOP.
                end = int(rise) + idle_points
                if (not scl_high[rise] or end >= scl.time.size
                        or not np.all(scl_high[rise:end])):
                    continue
                next_edge_index = np.searchsorted(scl_edges, rise, side="right")
                if next_edge_index < scl_edges.size and scl_edges[next_edge_index] < end:
                    continue
                stops.append(float(data.time[int(rise)]))
        return max(stops) if stops else None

    def _vertical_clipping_candidates(self, maxima: dict[str, float | None],
                                      minima: dict[str, float | None],
                                      sources: Iterable[str]) -> dict[str, str]:
        """Return channels whose measured extrema touch the visible rails.

        Scope ``MAXimum``/``MINimum`` is trustworthy only when the acquired
        trace has vertical room.  Derive each channel's screen-voltage bounds
        from the same POSITION/OFFSet convention used by trigger visibility.
        An extremum inside 0.20 division of either bound is treated as
        suspicious; this deliberately favours one conservative re-capture
        over fitting the final scale to a clipped peak.
        """
        scope = self._require_scope()
        guard_divisions = .20
        suspected: dict[str, str] = {}
        for source in sources:
            maximum, minimum = maxima.get(source), minima.get(source)
            scope_clipping = self._scope_channel_clipping(source)
            if scope_clipping is True:
                suspected[source] = "scope CH:CLIP?=1"
                continue
            # This MSO64B exposes an explicit ADC clipping flag. When it is
            # available and clear, trust it rather than inferring clipping
            # from a trace near the edge of the stacked display.
            if scope_clipping is False:
                continue
            if maximum is None or minimum is None:
                continue
            try:
                scale = float(scope.query(f"{source}:SCAle?"))
                position = float(scope.query(f"{source}:POSition?"))
                try:
                    offset = float(scope.query(f"{source}:OFFSet?"))
                except Exception:
                    offset = 0.0
            except Exception as error:
                # A firmware that lacks one display query should still allow
                # the existing Maximum/Minimum calibration path to proceed.
                LOG.debug("Could not evaluate clipping on %s: %s", source, error)
                continue
            if not (math.isfinite(scale) and scale > 0 and math.isfinite(position)
                    and math.isfinite(offset)):
                continue
            lower = offset + (-5.0 - position) * scale
            upper = offset + (5.0 - position) * scale
            guard = guard_divisions * scale
            near_low = float(minimum) <= lower + guard
            near_high = float(maximum) >= upper - guard
            if near_low or near_high:
                edge = "lower" if near_low and not near_high else "upper" if near_high and not near_low else "both"
                suspected[source] = (
                    f"{edge} rail: Min={float(minimum):.4g} V, Max={float(maximum):.4g} V, "
                    f"visible {lower:.4g}..{upper:.4g} V"
                )
        return suspected

    def _scope_channel_clipping(self, source: str) -> bool | None:
        """Return the MSO6 channel clipping flag, or None if unsupported.

        Firmware 1.44 on the attached MSO64B implements ``CHx:CLIP?`` and
        returns ``1`` for the yellow front-panel *Clipping* badge.  Keep the
        query bounded for older firmware which may not implement this command;
        callers then fall back to the display-bound calculation.
        """
        scope = self._require_scope()
        previous_timeout = getattr(scope, "timeout", None)
        try:
            if previous_timeout is not None:
                scope.timeout = min(int(previous_timeout), 750)
            response = str(scope.query(f"{source}:CLIP?")).strip().casefold()
            if response in {"1", "on", "true"}:
                return True
            if response in {"0", "off", "false"}:
                return False
        except Exception as error:
            LOG.debug("Scope clipping flag is unavailable on %s: %s", source, error)
        finally:
            if previous_timeout is not None:
                try:
                    scope.timeout = previous_timeout
                except Exception:
                    pass
        return None

    def _require_completed_single_capture(self, timeout_seconds: float = 5.0) -> None:
        self.wait_for_capture(threading.Event(), timeout_seconds)

    @staticmethod
    def _i2c_common_voltage_scale(maxima: dict[str, float | None],
                                  minima: dict[str, float | None],
                                  sources: Iterable[str], nominal_vdd: float) -> float:
        """Return one safe stacked V/div after an unclipped acquisition."""
        active_sources = tuple(sources)
        # TOP represents the steady logic-high rail (VDD); MAXimum is kept
        # separately so overshoot still receives display headroom.
        measured_high = max(float(maxima[source]) for source in active_sources)
        measured_low = min(float(minima[source]) for source in active_sources)
        desired_low = measured_low - .3
        desired_high = max(float(nominal_vdd), measured_high) + .3
        rule_offset = float(I2C_100KHZ_SCOPE_RULE["channel_offset"])
        required_scale = (desired_high - desired_low) / 9.0
        # Preserve the validated 3.3 V I²C presentation as the nominal
        # floor: a 3.3 V rail uses 600 mV/div even if one particular frame
        # happens to have unusually small overshoot/undershoot.  Other rails
        # scale proportionally, while the real MAXimum/MINimum envelope below
        # can only request a wider value.
        nominal_floor = (float(I2C_100KHZ_SCOPE_RULE["channel_scale"])
                         * max(float(nominal_vdd), .1) / 3.3)
        required_scale = max(required_scale, nominal_floor)
        for source in active_sources:
            target_position = float(I2C_100KHZ_SCOPE_RULE["channel_positions"][source])
            required_scale = max(
                required_scale,
                (desired_high - rule_offset) / max(5.0 - target_position, .25),
                (rule_offset - desired_low) / max(5.0 + target_position, .25),
            )
        return TekMSO64._next_scope_scale(required_scale)

    @staticmethod
    def _i2c_fast_capture_time_scale(frequency: float | None) -> float:
        """Return a direct first time/div estimate without trial stepping.

        About 96 clock periods across the ten horizontal divisions is wide
        enough for the BMC I²C transaction while still exposing individual
        clocks.  If frequency is not available yet, use the approved 100 kHz
        layout as the first useful capture rather than walking down from a
        millisecond-scale view one step per BMC command.
        """
        baseline = float(I2C_100KHZ_SCOPE_RULE["time_per_div"])
        if frequency is not None and math.isfinite(frequency) and frequency > 0:
            baseline = 9.6 / float(frequency)
        return TekMSO64._next_scope_scale(baseline)

    @staticmethod
    def _i2c_nominal_voltage(tops: dict[str, float | None],
                             maxima: dict[str, float | None],
                             sources: Iterable[str]) -> tuple[float, float]:
        """Return measured and common-rounded I²C logic-high rail voltage.

        Tekscope TOP is the stable upper logic level and intentionally avoids
        classifying an overshoot peak as VDD.  MAXimum is only a fallback when
        this particular capture has no valid high plateau on a channel.
        """
        active_sources = tuple(sources)
        values = [float(tops[source]) for source in active_sources
                  if tops.get(source) is not None and float(tops[source]) > .1]
        if not values:
            values = [float(maxima[source]) for source in active_sources
                      if maxima.get(source) is not None and float(maxima[source]) > .1]
        if not values:
            raise RuntimeError("Scope TOP/Maximum cannot determine the I²C logic-high rail.")
        values.sort()
        middle = len(values) // 2
        measured = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
        common_rails = (.75, .8, .9, 1.0, 1.05, 1.1, 1.2, 1.35, 1.5, 1.8,
                        2.5, 3.0, 3.3, 3.6, 5.0, 5.5)
        common = min(common_rails, key=lambda value: abs(value - measured))
        # Round only a normal tolerance around a standard rail.  A board with
        # an uncommon supply must retain the actual measured value.
        nominal = common if abs(common - measured) <= max(.05, common * .08) else measured
        return measured, nominal

    def _relieve_i2c_clipping(self, clipping: dict[str, str]) -> str:
        """Widen only clipped lanes, then require a new triggered frame."""
        scope = self._require_scope()
        adjustments: list[str] = []
        for source, reason in clipping.items():
            attempts = self._i2c_clipping_attempts.get(source, 0)
            if attempts >= 6:
                raise RuntimeError(
                    f"{source} remains clipped after {attempts} voltage/div increases: {reason}")
            current = float(scope.query(f"{source}:SCAle?"))
            desired = self._step_scope_scale(current, current, 1)
            if desired <= current * 1.001:
                desired = current * 2.0
            scope.write(f"{source}:SCAle {desired:.12g}")
            scope.write(f"{source}:POSition {I2C_100KHZ_SCOPE_RULE['channel_positions'][source]:.12g}")
            try:
                scope.query("*OPC?")
                applied = float(scope.query(f"{source}:SCAle?"))
            except Exception as error:
                raise RuntimeError(f"Could not verify {source} voltage/div after clipping correction: {error}") from error
            if applied <= current * 1.001:
                raise RuntimeError(
                    f"Scope did not increase {source} voltage/div from {current * 1e3:g} mV/div")
            self._i2c_clipping_attempts[source] = attempts + 1
            adjustments.append(
                f"{source} {current * 1e3:g}->{applied * 1e3:g} mV/div ({reason})")
        self._i2c_voltage_config_fixed = False
        self.i2c_display_needs_recapture = True
        return "Clipping detected; widened affected channel(s), then require trigger + script: " + "; ".join(adjustments)

    def _i2c_reference_scale_from_clear_lanes(self, clipping: dict[str, str],
                                               sources: Iterable[str]) -> float | None:
        """Infer a common I²C V/div when the new Single capture is absent.

        All four I²C probe points belong to the same pull-up rail.  A retained
        screen can therefore have CH1 clipped while the other non-clipping
        stacked lanes already show the appropriate common V/div.  Use their
        median only as a no-frame fallback; normal acquisition Maximum/Minimum
        calibration always takes precedence.
        """
        scope = self._require_scope()
        scales: list[float] = []
        for source in sources:
            if source in clipping:
                continue
            try:
                value = float(scope.query(f"{source}:SCAle?"))
            except Exception:
                continue
            if math.isfinite(value) and value > 0:
                scales.append(value)
        if len(scales) < 2:
            return None
        scales.sort()
        middle = len(scales) // 2
        median = scales[middle] if len(scales) % 2 else (scales[middle - 1] + scales[middle]) / 2
        return self._next_scope_scale(median)

    def _configure_i2c_measurement_driven_display(self) -> str:
        """Fit voltage from all-channel Maximum/Minimum, then time from fSCL/STOP."""
        scope = self._require_scope()
        sources = self.displayed_channels()
        if len(sources) < 2:
            raise ValueError("Display the mapped I2C clock and data channels before configuring the view.")
        # Phase 1: do not trust any analog amplitude while the scope itself
        # reports clipping.  Expand only the affected input, acquire the same
        # script traffic again, and reassess from the fresh record.
        clipping = {
            source: "scope CH:CLIP?=1"
            for source in sources if self._scope_channel_clipping(source) is True
        }
        if clipping:
            return self._relieve_i2c_clipping(clipping)

        # Phase 2: this acquisition has no explicit clipping flag. Read the
        # scope measurements now, not before Phase 1. TOP determines nominal
        # VDD, while MAXimum/MINimum reserve space for overshoot/undershoot.
        maxima = {source: self._scope_measurement_value(8, "MAXimum", source)
                   for source in sources}
        minima = {source: self._scope_measurement_value(9, "MINimum", source, positive_only=False)
                   for source in sources}
        tops = {source: self._scope_measurement_value(10, "TOP", source)
                for source in sources}
        # Older MSO firmware may not implement CH:CLIP?. Retain the former
        # screen-bound guard strictly as a fallback, and still re-capture
        # before allowing its extrema to choose the final display scale.
        clipping = self._vertical_clipping_candidates(maxima, minima, sources)
        if clipping:
            return self._relieve_i2c_clipping(clipping)
        # This saved acquisition is clean, so it can fit both axes without
        # inheriting a recapture request from an earlier clipping-only phase.
        self.i2c_display_needs_recapture = False
        fast_mode = self.i2c_fast_config_enabled
        fast_note = (" Fast config used this unclipped frame for a direct display fit; "
                     "a final BMC capture is required after a scale change."
                     if fast_mode else "")
        measured_vdd, nominal_vdd = self._i2c_nominal_voltage(tops, maxima, sources)
        # Always inspect the current vertical window.  A previous Config
        # Scope invocation may have marked its voltage fit as complete, but a
        # later board transaction or a manual V/div change can clip a channel
        # again.  In that case it must take priority over the time/div phase.
        if clipping:
            # Use the scope's acquisition Maximum/Minimum, not the visually
            # clipped pixels, to calculate the final stacked scale directly.
            usable_extrema = all(maxima[source] is not None and minima[source] is not None for source in sources)
            target = self._i2c_common_voltage_scale(maxima, minima, sources, nominal_vdd) if usable_extrema else None
            target_note = "scope Maximum/Minimum"
            if target is None:
                target = self._i2c_reference_scale_from_clear_lanes(clipping, sources)
                target_note = "median V/div of non-clipping I²C lanes"
            if target is not None:
                current_scales = [float(scope.query(f"{source}:SCAle?")) for source in sources]
                if all(math.isclose(current, target, rel_tol=.01, abs_tol=1e-12)
                       for current in current_scales):
                    # All channels already use the calculated target but an
                    # edge still touches a rail.  The extrema were likely
                    # censored, so take exactly one conservative wider step.
                    target = self._step_scope_scale(target, target, 1)
            adjustments: list[str] = []
            # MAXimum/MINimum is acquired before display positioning and is
            # still valid on this MSO64B when a trace is visually clipped.
            # Fit all lanes directly in one SCPI transaction; do not waste
            # several BMC runs stepping CH2 from 2 -> 1 -> .8 -> .6 V/div.
            affected_sources = sources if target is not None else tuple(clipping)
            for source in affected_sources:
                current = float(scope.query(f"{source}:SCAle?"))
                reason = clipping.get(source, target_note)
                desired = target
                if desired is None:
                    attempts = self._i2c_clipping_attempts.get(source, 0)
                    if attempts >= 4:
                        raise RuntimeError(
                            f"{source} remains clipped after {attempts} verified voltage/div changes "
                            f"(currently {current * 1e3:g} mV/div): {clipping[source]}"
                        )
                    desired = self._step_scope_scale(current, current, 1)
                    self._i2c_clipping_attempts[source] = attempts + 1
                if math.isclose(current, desired, rel_tol=.01, abs_tol=1e-12):
                    continue
                scope.write(f"{source}:SCAle {desired:.12g}")
                scope.write(f"{source}:POSition {I2C_100KHZ_SCOPE_RULE['channel_positions'][source]:.12g}")
                # SCPI writes are asynchronous on an MSO6.  Read the value
                # back before asking the BMC to create another capture; this
                # turns an ignored/queued command into an explicit error
                # instead of an endless clipping-recapture loop.
                try:
                    scope.query("*OPC?")
                    applied = float(scope.query(f"{source}:SCAle?"))
                except Exception as error:
                    raise RuntimeError(f"Could not verify {source} voltage/div after clipping correction: {error}") from error
                if not math.isclose(applied, desired, rel_tol=.01, abs_tol=1e-12):
                    raise RuntimeError(
                        f"Scope did not apply {source} voltage/div {desired * 1e3:g} mV/div "
                        f"(read back {applied * 1e3:g} mV/div)"
                    )
                adjustments.append(
                    f"{source} {current * 1e3:g}->{applied * 1e3:g} mV/div verified ({reason})")
            if adjustments:
                self._i2c_voltage_config_fixed = False
                self.i2c_display_needs_recapture = True
                return ("Possible vertical clipping; applied common I²C voltage/div "
                        "and require one re-trigger: " + "; ".join(adjustments))

        # A vertical adjustment does not invalidate the time geometry of this
        # already-completed acquisition.  Keep both calibration phases in the
        # same Config Scope pass, then use the *one* following trigger/script
        # transaction to verify the new V/div and any time/div adjustment.
        # Previously this method returned immediately after setting V/div;
        # Config Scope therefore ran the BMC command once solely for voltage
        # and then several more times for time/div, even though the voltage
        # target had already been calculated correctly.
        voltage_changed = False
        voltage_note = ""
        if not self._i2c_voltage_config_fixed:
            # Starting/restarting the voltage phase begins a new independent
            # horizontal-fit transaction; discard any previous direction lock.
            self._i2c_time_direction = None
            if any(maxima[source] is None or minima[source] is None for source in sources):
                self.i2c_display_needs_recapture = True
                return "Scope Maximum/Minimum is not valid yet; keeping voltage/div and requesting another capture."
            measured_high = max(float(maxima[source]) for source in sources)
            # Keep a nominal high reference for the horizontal-fit phase.
            # At an extremely narrow timebase the visible window can contain
            # only idle-low samples; then scope Mean and Top are both near
            # zero and must never be interpreted as an overly wide view.
            self._i2c_voltage_reference = measured_high
            # One target must satisfy both the global Maximum/Minimum range
            # and every stacked lane's actual screen geometry.  Keeping this
            # as one calculation avoids a target/clipping toggle loop.
            target = self._i2c_common_voltage_scale(maxima, minima, sources, nominal_vdd)
            changed = False
            summary: list[str] = []
            for source in sources:
                current = float(scope.query(f"{source}:SCAle?"))
                measured_max = float(maxima[source])
                measured_min = float(minima[source])
                # All channels share the same window based on the largest
                # Maximum and smallest Minimum, with the requested 0.3 V
                # headroom above and below. The MSO64 stacked lane provides
                # nine useful vertical divisions. Example: Max=3.728 V and
                # Min=-0.8663 V needs a 5.1943 V window with ±0.3 V margin;
                # 5.1943/9=0.577 V/div, so the correct scope step is
                # 600 mV/div (not 800 mV/div or 1 V/div).
                # At this point the fresh capture has passed the clipping
                # guard above, so Maximum/Minimum describe the actual analog
                # envelope.  Apply the calculated common target directly.
                # Stepping one 1-2-5 rung here left a channel at 2 -> 1 ->
                # 0.8 -> 0.6 V/div over several script runs, which looked as
                # if Config scope only removed clipping without calibrating.
                applied = target
                if not math.isclose(current, applied, rel_tol=.01, abs_tol=1e-12):
                    scope.write(f"{source}:SCAle {applied:.12g}")
                    changed = True
                # Preserve the known-good stacked lane positions instead of
                # forcing every trace to one common POSITION. The latter is
                # what expanded the screen to roughly -3 V .. +6 V.
                scope.write(f"{source}:POSition {I2C_100KHZ_SCOPE_RULE['channel_positions'][source]:.12g}")
                summary.append(
                    f"{source} Max={measured_max:.4g} V Min={measured_min:.4g} V, "
                    f"{current * 1e3:g}->{applied * 1e3:g} mV/div (target {target * 1e3:g})"
                )
            trigger_level = nominal_vdd * float(I2C_100KHZ_SCOPE_RULE["trigger_level_ratio"])
            scope.write(f"TRIGger:A:LEVel:{self.i2c_trigger_source} {trigger_level:.12g}")
            self._ensure_trigger_visible(self.i2c_trigger_source, trigger_level)
            # Do not split the V/div and time/div phases into separate BMC
            # captures.  Confirm that the scope accepted all four common
            # scales, then carry this capture directly into the time phase.
            # The next capture (only if a scale actually changed) still
            # checks CH:CLIP? before accepting the result.
            try:
                scope.query("*OPC?")
                for source in sources:
                    applied = float(scope.query(f"{source}:SCAle?"))
                    if not math.isclose(applied, target, rel_tol=.01, abs_tol=1e-12):
                        raise RuntimeError(
                            f"Scope did not apply common {target * 1e3:g} mV/div to {source} "
                            f"(read back {applied * 1e3:g} mV/div)")
            except Exception as error:
                raise RuntimeError(f"Could not verify final common I²C voltage/div: {error}") from error
            voltage_changed = changed
            self._i2c_voltage_config_fixed = True
            if changed:
                voltage_note = (f"Voltage/div finalized from unclipped TOP={measured_vdd:.4g} V "
                                f"(VDD={nominal_vdd:.4g} V): " + "; ".join(summary) + ". ")
            # fSCL/Mean/Top are independent of vertical scaling, so continue
            # into the horizontal phase in this same Config Scope call. The
            # caller will still trigger/run once more after any time change.
            LOG.info("Voltage/div fixed at %.6g V/div; continuing to time/div.", target)

        current = float(scope.query("HORizontal:MODE:SCAle?"))
        frequency = self._scope_measurement_value(7, "FREQuency", self.i2c_trigger_source)
        fast_time_target = self._i2c_fast_capture_time_scale(frequency)
        mean = self._scope_measurement_value(6, "MEAN", self.i2c_trigger_source)
        top = self._scope_measurement_value(5, "TOP", self.i2c_trigger_source)
        if mean is not None and top is not None:
            # Sparse I²C activity on an overly wide timebase leaves SCL high
            # for nearly the whole record, hence Mean ~= Top. A clear gap
            # means the view is too narrow for the requested frame. Use a
            # dead band so noisy boundary captures cannot oscillate.
            difference = abs(top - mean)
            near_limit = max(.05, abs(top) * .08)
            far_limit = max(.10, abs(top) * .20)
            minimum_valid_high = max(.25, self._i2c_voltage_reference * .30)
            if abs(top) < minimum_valid_high:
                # The current horizontal window does not include a real
                # logic-high level. It is necessarily too narrow regardless
                # of Mean≈Top, so expand it until the waveform reappears.
                derived_direction: int | None = 1
                derived_state = (f"too small (Top={top:.4g} V below "
                                 f"valid high {minimum_valid_high:.4g} V)")
            elif difference <= near_limit:
                derived_direction: int | None = -1
                derived_state = "too large (Mean near Top)"
            elif difference >= far_limit:
                derived_direction = 1
                derived_state = "too small (Mean differs from Top)"
            else:
                derived_direction = None
                derived_state = "borderline (retaining stable direction)"
            mean_text = f"Mean={mean:.4g} V, Top={top:.4g} V"
        else:
            # Until both scope measurements are valid, widen cautiously; a
            # later iteration will select the Mean/Top-derived direction.
            derived_direction = 1
            derived_state = "undetermined (Mean/Top unavailable)"
            mean_text = "Mean/Top=N/A"

        # Choose the direction once for this Config Scope transaction, then
        # keep it through all re-triggered captures. Re-evaluating direction
        # after every display correction makes the algorithm ping-pong around
        # the point where Mean starts separating from Top.
        if derived_direction is None:
            if self._i2c_time_direction is None:
                self._i2c_time_direction = 1
                time_state = "borderline; defaulting to increase"
            else:
                time_state = ("borderline; retaining decrease" if self._i2c_time_direction < 0
                              else "borderline; retaining increase")
        elif self._i2c_time_direction is None:
            self._i2c_time_direction = derived_direction
            time_state = derived_state
        else:
            time_state = ("locked decrease for this Config Scope run" if self._i2c_time_direction < 0
                          else "locked increase for this Config Scope run")
        direction = self._i2c_time_direction

        # An idle-dominated capture (Mean≈Top) is visibly too wide. Correct
        # it immediately, before spending time transferring four large
        # waveform records to search for STOP. At this stage any apparent
        # STOP is far too compressed to be trustworthy anyway. Once the
        # active frame occupies enough of the screen, Mean separates from Top
        # and the normal frequency/STOP phase below takes over.
        if direction < 0 and derived_direction == -1:
            # Mean≈Top means the record is overwhelmingly idle-high.  Put the
            # first useful I²C-sized view on screen directly; iterating
            # 1 ms -> 800 -> 600 us spends a complete BMC transaction per
            # step without adding measurement information.
            applied = fast_time_target if fast_time_target < current else self._next_scope_scale(current * .25)
            scope.write("HORizontal:MODE MANUAL")
            scope.write(f"HORizontal:MODE:SCAle {applied:.12g}")
            self._ensure_trigger_time_visible()
            # STOP is not visible yet, so the direct I²C-sized timebase must
            # be verified with a fresh Single-triggered BMC transaction.
            self.i2c_display_needs_recapture = True
            return voltage_note + (f"{mean_text}; time/div is {time_state}. Decreasing "
                    f"{current * 1e6:g}->{applied * 1e6:g} us/div directly before "
                    "searching for frequency/STOP.") + fast_note

        if frequency is None:
            # Frequency needs another capture, but use the approved I²C view
            # as a direct jump whenever it is in the required direction.
            applied = fast_time_target
            if ((direction > 0 and applied <= current)
                    or (direction < 0 and applied >= current)):
                applied = self._step_scope_scale(current, current, direction)
            if math.isclose(applied, current, rel_tol=.001, abs_tol=1e-15):
                applied = current * (2.0 if direction > 0 else .5)
            scope.write("HORizontal:MODE MANUAL")
            scope.write(f"HORizontal:MODE:SCAle {applied:.12g}")
            self._ensure_trigger_time_visible()
            # There is no valid fSCL/STOP geometry in this frame yet.
            self.i2c_display_needs_recapture = True
            action = "Increasing" if direction > 0 else "Decreasing"
            return voltage_note + (f"{mean_text}; time/div is {time_state}. Scope fSCL is not valid yet; "
                    f"{action} {current * 1e6:g}->{applied * 1e6:g} us/div before searching for STOP.") + fast_note

        # fSCL is now confirmed by the scope. Use the reduced waveform only
        # for the second step: locate STOP and frame it at the right margin.
        waveform_error: Exception | None = None
        try:
            waveforms = {source: self.read_waveform(source, reduced_transfer=True) for source in sources}
            stop_time = self._stop_time_from_waveforms(waveforms, self.i2c_trigger_source)
        except Exception as error:
            # A valid scope fSCL is enough to keep widening the time view;
            # do not abandon Config Scope merely because the reduced transfer
            # is not readable on this one intermediate acquisition.
            stop_time = None
            waveform_error = error
        if stop_time is None:
            # fSCL is valid but STOP is outside the record.  Use the
            # frequency-derived I²C view directly; only move farther if the
            # observed Mean/Top direction proves that it is still unsuitable.
            if direction > 0:
                applied = max(fast_time_target, current * 2.0)
            else:
                applied = min(fast_time_target, current * .25)
            applied = self._next_scope_scale(applied)
            if math.isclose(applied, current, rel_tol=.001, abs_tol=1e-15):
                applied = current * (2.0 if direction > 0 else .5)
            scope.write("HORizontal:MODE MANUAL")
            scope.write(f"HORizontal:MODE:SCAle {applied:.12g}")
            self._ensure_trigger_time_visible()
            # A frame without STOP cannot be the final presentation.
            self.i2c_display_needs_recapture = True
            frequency_text = f"{frequency * 1e-3:.4g} kHz"
            waveform_note = f" Reduced waveform pending ({waveform_error})." if waveform_error else ""
            action = "Increasing" if direction > 0 else "Decreasing"
            return voltage_note + (f"{mean_text}; time/div is {time_state}. Scope fSCL={frequency_text}; "
                    f"STOP not found in waveform.{waveform_note} {action} "
                    f"{current * 1e6:g}->{applied * 1e6:g} us/div.") + fast_note
        # Trigger zero is held at division 2. Put STOP at division 9, i.e.
        # 7 divisions after the trigger, one division from the right edge.
        target = self._next_scope_scale(max(abs(stop_time) / 7.0, 1e-12))
        # STOP belongs to the already-captured transaction, so it gives an
        # exact horizontal target.  Apply that supported scale directly;
        # moving one 1-2-5 rung at a time only repeats the BMC command.
        applied = target
        scope.write("HORizontal:MODE MANUAL")
        scope.write(f"HORizontal:MODE:SCAle {applied:.12g}")
        self._ensure_trigger_time_visible()
        # The present frame chose the scale. If it changed, acquire exactly
        # one new BMC transaction at that scale; when STOP then remains in
        # place and no scale changes, that new capture is the final one.
        self.i2c_display_needs_recapture = (voltage_changed
                                            or not math.isclose(current, applied, rel_tol=.01, abs_tol=1e-12)
                                            or not math.isclose(applied, target, rel_tol=.01, abs_tol=1e-12))
        if not self.i2c_display_needs_recapture:
            # A later user-initiated Config Scope begins at the voltage phase
            # again rather than reusing this completed transaction.
            self._i2c_voltage_config_fixed = False
            self._i2c_time_direction = None
        frequency_text = f"{frequency * 1e-3:.4g} kHz" if frequency else "N/A"
        return voltage_note + (f"Time/div from scope fSCL={frequency_text}; STOP={stop_time * 1e6:.4g} us; "
                f"{current * 1e6:g}->{applied * 1e6:g} us/div (STOP targets 1 division from right).") + fast_note

    @_scope_transaction
    def configure_i2c_100khz_display(self) -> str:
        """Fit the latest four-channel I²C frame to the approved scope layout.

        The method reads the current acquisition first.  It therefore chooses
        voltage/div and time/div from actual amplitude/frame bounds, instead
        of using a blind preset which can clip a changed board or leave most
        of the graticule idle.
        """
        scope = self._require_scope()
        self._require_completed_single_capture()
        return self._configure_i2c_measurement_driven_display()
        # Config scope needs edge/frame geometry, not every raw point. Use
        # the instrument's reduced display transfer only here; measurement,
        # viewer and export paths continue to call ``read_waveform`` at FULL.
        waveforms = {source: self.read_waveform(source, reduced_transfer=True)
                     for source in ("CH1", "CH2", "CH3", "CH4")}
        settings = {source: self._i2c_vertical_settings(waveform, source)
                    for source, waveform in waveforms.items()}
        analysis_source, frame, clock_period = self._i2c_clock_from_capture(waveforms)
        frame_start, frame_end = frame
        # Use a supported/common division step so every correction can be
        # reproduced by a subsequent Single-triggered script run.
        time_scale = self._next_scope_scale(self._i2c_time_scale(frame_end - frame_start, clock_period))
        center_time = (frame_start + frame_end) / 2
        rule = I2C_100KHZ_SCOPE_RULE
        previous_timeout = scope.timeout
        try:
            scope.timeout = min(previous_timeout, SCOPE_CURSOR_TIMEOUT_MS)
            try:
                previous_time_scale = float(scope.query("HORizontal:MODE:SCAle?"))
            except Exception:
                previous_time_scale = None
            target_time_scale = time_scale
            if previous_time_scale is not None:
                time_scale = self._step_scope_scale(previous_time_scale, target_time_scale)
            # A 15 % band avoids needless traffic reruns due to normal 1-2-5
            # rounding, while catching both a tiny frame (time/div too large)
            # and a clipped frame (time/div too small).
            self.i2c_display_needs_recapture = (
                previous_time_scale is None
                or not math.isclose(previous_time_scale, time_scale, rel_tol=.01, abs_tol=1e-12)
                or not math.isclose(time_scale, target_time_scale, rel_tol=.01, abs_tol=1e-12)
            )
            previous_voltage_scales: dict[str, float | None] = {}
            for source in settings:
                try:
                    previous_voltage_scales[source] = float(scope.query(f"{source}:SCAle?"))
                except Exception:
                    previous_voltage_scales[source] = None
            target_settings = settings
            settings = {
                source: (
                    target_settings[source][0] if previous_voltage_scales[source] is None
                    else self._step_scope_scale(float(previous_voltage_scales[source]), target_settings[source][0]),
                    target_settings[source][1], target_settings[source][2],
                )
                for source in target_settings
            }
            if any(previous_voltage_scales[source] is None
                   or not math.isclose(float(previous_voltage_scales[source]), settings[source][0], rel_tol=.01, abs_tol=1e-12)
                   or not math.isclose(settings[source][0], target_settings[source][0], rel_tol=.01, abs_tol=1e-12)
                   for source in settings):
                self.i2c_display_needs_recapture = True
            scope.write(f"DISPlay:WAVEView1:VIEWStyle {rule['view_style']}")
            scope.write("HORizontal:MODE MANUAL")
            scope.write(f"HORizontal:RECOrdlength {rule['record_length']}")
            scope.write(f"HORizontal:MODE:SCAle {time_scale:.12g}")
            self._ensure_trigger_time_visible()
            for source, (scale, position, _high) in settings.items():
                channel = source.removeprefix("CH")
                scope.write(f"SELect:CH{channel} ON")
                scope.write(f"CH{channel}:SCAle {scale:.12g}")
                scope.write(f"CH{channel}:POSition {position:.12g}")
                scope.write(f"CH{channel}:OFFSet {rule['channel_offset']:.12g}")
            # Preserve the operator-configured trigger channel/type/slope.
            # A low fixed level is used only to make the next command capture
            # resilient while time/div and volts/div are being fitted.
            scope.write(f"TRIGger:A:LEVel:{self.i2c_trigger_source} {I2C_DISCOVERY_TRIGGER_LEVEL:.12g}")
            self._ensure_trigger_visible(self.i2c_trigger_source, I2C_DISCOVERY_TRIGGER_LEVEL)
            scope.query("*OPC?")
        finally:
            scope.timeout = previous_timeout
        summary = ", ".join(f"{source} {settings[source][0] * 1e3:g} mV/div"
                            for source in ("CH1", "CH2", "CH3", "CH4"))
        frequency_text = (f"{1 / clock_period * 1e-3:.4g} kHz" if clock_period else "unknown clock rate")
        recapture_text = (" A fresh capture will verify the corrected time/div."
                          if self.i2c_display_needs_recapture else
                          " Time/div already fits the captured frame.")
        return (f"Configured STACKED I²C view: {time_scale * 1e6:g} µs/div, {frequency_text}; "
                f"frame {frame_start * 1e6:.3g}–{frame_end * 1e6:.3g} µs; {summary}.{recapture_text}")

    @_scope_transaction
    def put_cursors(self, t1: float, t2: float, horizontal_level: float | None = None,
                    view_limits: tuple[float, float] | None = None,
                    visible_sources: Iterable[str] | None = None,
                    show_cursors: bool = True) -> None:
        """Frame one result, then set its instrument screen cursors.

        ``view_limits`` uses waveform time coordinates and deliberately
        mirrors WaveformPlotter's window selection.  Delayed horizontal mode
        makes the midpoint of that window the center of the MSO64 screen.
        """
        scope = self._require_scope()
        previous_timeout = scope.timeout
        try:
            scope.timeout = min(previous_timeout, SCOPE_CURSOR_TIMEOUT_MS)
            if visible_sources is not None:
                visible = {source.upper().strip() for source in visible_sources}
                # A scope capture must show only the electrical participants
                # in a result.  This keeps a single-line metric readable and
                # limits setup/hold captures to the intended SCL/SDA pair.
                for source in self.physical_channels:
                    scope.write(f"SELect:{source} {'ON' if source in visible else 'OFF'}")
            if view_limits is not None:
                left, right = sorted(view_limits)
                span = max(right - left, 1e-12)
                scope.write("HORizontal:MODE MANUAL")
                scope.write(f"HORizontal:MODE:SCAle {span / 10:.12g}")
                scope.write("HORizontal:DELay:MODe 1")
                scope.write(f"HORizontal:DELay:TIME {(left + right) / 2:.12g}")
                scope.write("HORizontal:DELay:POSition 50")
            if show_cursors:
                scope.write(f"{self._SCREEN_CURSOR}:MODE INDEPENDENT")
                if horizontal_level is None:
                    # MSO64B provides dedicated vertical-bar cursors for
                    # timing.  Unlike Screen cursors, these never render a
                    # horizontal companion cursor.
                    scope.write(f"{self._SCREEN_CURSOR}:FUNCTION VBARS")
                    scope.write(f"{self._SCREEN_CURSOR}:SCREEN:AXPOSITION {t1:.12g}")
                    scope.write(f"{self._SCREEN_CURSOR}:SCREEN:BXPOSITION {t2:.12g}")
                else:
                    # Dedicated horizontal-bar cursors are used only for
                    # voltage/ringback/overshoot measurements.
                    scope.write(f"{self._SCREEN_CURSOR}:FUNCTION HBARS")
                    scope.write(f"{self._SCREEN_CURSOR}:SCREEN:AYPOSITION {horizontal_level:.12g}")
                    scope.write(f"{self._SCREEN_CURSOR}:SCREEN:BYPOSITION {horizontal_level:.12g}")
                scope.write(f"{self._SCREEN_CURSOR}:STATE 1")
            else:
                scope.write(f"{self._SCREEN_CURSOR}:STATE 0")
            # Ensure the horizontal view and cursors have been processed
            # before SAVE:IMAGE captures the screen.
            scope.query("*OPC?")
        finally:
            scope.timeout = previous_timeout

    @_scope_transaction
    def hardcopy(self, destination: Path) -> None:
        """Save the MSO64 screen PNG returned over the active remote connection.

        This is intentionally a scope screen capture, not a matplotlib render
        of downloaded samples.  MSO64B firmware saves a screen image to its
        own C: drive, then streams that file through FILESystem:READFile.
        The returned PNG preserves the graticule, channel labels and hardware
        cursor readouts exactly as visible on the instrument.
        """
        scope = self._require_scope()
        previous_timeout = scope.timeout
        previous_chunk_size = scope.chunk_size
        try:
            scope.timeout = min(previous_timeout, SCOPE_HARDCOPY_TIMEOUT_MS)
            scope.chunk_size = 1024 * 1024
            remote_name = f"C:\\hw_validation_{uuid.uuid4().hex}.png"
            scope.write(f'SAVE:IMAGE "{remote_name}"')
            # SAVE:IMAGE is asynchronous; wait for the scope's filesystem to
            # contain a complete image before asking to read it.
            scope.query("*OPC?")
            # READFile is a command (not a SCPI query); it streams a binary
            # file response immediately after the command.
            scope.write(f'FILESystem:READFile "{remote_name}"')
            response = scope.read_raw()
        finally:
            # Best-effort cleanup keeps temporary screenshot files off the
            # scope even when the transfer times out or gets interrupted.
            try:
                if "remote_name" in locals():
                    scope.write(f'FILESystem:DELEte "{remote_name}"')
            except Exception:
                pass
            scope.timeout = previous_timeout
            scope.chunk_size = previous_chunk_size
        png_offset = response.find(b"\x89PNG\r\n\x1a\n")
        if png_offset < 0:
            raise RuntimeError("Scope hardcopy response did not contain PNG image data.")
        data = response[png_offset:]
        if not data.startswith(b"\x89PNG"):
            raise RuntimeError("Scope did not return a PNG hardcopy over VISA.")
        destination.write_bytes(data)


def capture_scope_png(scope: object, *args, **kwargs) -> bool:
    if isinstance(scope, TekMSO64):
        with scope.io_lock:
            return _capture_scope_png(scope, *args, **kwargs)
    return _capture_scope_png(scope, *args, **kwargs)


def _capture_scope_png(scope: object, t1: float, t2: float, horizontal_level: float | None,
                      destination: Path, description: str,
                      view_limits: tuple[float, float] | None = None,
                      visible_sources: Iterable[str] | None = None,
                      show_cursors: bool = True) -> bool:
    """Capture one scope image without allowing capture trouble to stop a report.

    After the first cursor/hardcopy failure the scope capture path is disabled
    for the current run.  Local annotated plots are still created, avoiding a
    5-10 second retry for every measured specification.
    """
    if not getattr(scope, "supports_hardcopy", False):
        return False
    original_screen = None
    try:
        snapshot = getattr(scope, "snapshot_screen_state", None)
        if callable(snapshot):
            original_screen = snapshot()
        scope.put_cursors(t1, t2, horizontal_level, view_limits, visible_sources, show_cursors)
        scope.hardcopy(destination)
        return True
    except Exception as error:
        LOG.warning("Could not capture scope PNG for %s: %s", description, error)
        try:
            setattr(scope, "supports_hardcopy", False)
        except Exception:
            pass
        return False
    finally:
        if original_screen is not None:
            try:
                scope.restore_screen_state(original_screen)
            except Exception as error:
                LOG.warning("Could not restore scope screen after %s: %s", description, error)


def _validate_waveform(time: np.ndarray, volts: np.ndarray, channel: str) -> None:
    if time.ndim != 1 or volts.ndim != 1 or time.size != volts.size or time.size < 3:
        raise ValueError(f"{channel}: time and voltage must be one-dimensional arrays of equal length with at least 3 samples.")
    if not np.all(np.isfinite(time)) or not np.all(np.isfinite(volts)):
        raise ValueError(f"{channel}: waveform contains non-finite values.")
    intervals = np.diff(time)
    if not np.all(intervals > 0):
        raise ValueError(f"{channel}: time array must be strictly increasing.")
    interval = float(np.median(intervals))
    # Time values may be rounded when exported. Allow floating-point
    # quantization at the stored time origin, while rejecting missing samples.
    timestamp_roundoff = 4 * math.ulp(float(np.max(np.abs(time))))
    if np.any(np.abs(intervals - interval) > max(interval * 1e-5, timestamp_roundoff)):
        raise ValueError(f"{channel}: nonuniform sampling or a gap in the time array.")


class LocalWaveformSource:
    """Read numerical NumPy exports or Tektronix ASCII waveform pairs."""

    supports_hardcopy = False
    is_live_scope = False
    channels = tuple(f"CH{number}" for number in range(1, 9))

    def __init__(self, data_directory: Path) -> None:
        self.data_directory = data_directory

    def _array_paths(self, channel: str) -> tuple[Path, Path]:
        stem = channel.lower()
        root = self.data_directory
        nested = root / "waveforms"
        if nested.is_dir():
            root = nested
        return root / f"{stem}_time.npy", root / f"{stem}_volts.npy"

    @cached_property
    def _ascii_records(self) -> dict[str, tuple[Path, Path, str | None]]:
        records = {}
        seen_roles = set()
        files = {path.name.casefold(): path for path in self.data_directory.glob("*")
                 if path.is_file() and path.suffix.casefold() == ".dat"}
        for path in files.values():
            parts = re.split(r"[_ -]+", path.stem.upper())
            if len(parts) > 2 or any(part not in {*self.channels, "SCL", "SDA"} for part in parts):
                continue
            physical = [part for part in parts if part in self.channels]
            roles = [part for part in parts if part in {"SCL", "SDA"}]
            if len(physical) > 1 or len(roles) > 1:
                continue
            role = roles[0] if roles else None
            channel = physical[0] if physical else {"SCL": "CH1", "SDA": "CH2"}[role]
            if channel in records:
                raise ValueError(f"{channel}: ambiguous DAT filenames {records[channel][1].name} and {path.name}.")
            if role:
                if role in seen_roles:
                    raise ValueError(f"{role}: multiple DAT files name the same signal.")
                seen_roles.add(role)
            header = path.with_name(f"{path.stem}_hdr.dat")
            records[channel] = (files.get(header.name.casefold(), header), path, role)
        return records

    @property
    def signal_mapping(self) -> dict[str, str]:
        return {role: channel for channel, (_, _, role) in self._ascii_records.items() if role}

    def _ascii_paths(self, channel: str) -> tuple[Path, Path]:
        return self._ascii_records.get(
            channel, (self.data_directory / f"{channel}_hdr.dat", self.data_directory / f"{channel}.dat", None))[:2]

    @cached_property
    def timing_capture_settings(self) -> dict:
        folder = self.data_directory.parent if self.data_directory.name == "waveforms" else self.data_directory
        report = folder / "I2C_measurement.xlsx"
        if not report.is_file():
            return {}
        workbook = load_workbook(report, read_only=True, data_only=True)
        try:
            if "Setup" not in workbook.sheetnames:
                return {}
            rows = workbook["Setup"].iter_rows(min_row=2, max_col=3, values_only=True)
            return {key: value for section, key, value in rows if section == "scope_timing_capture"}
        finally:
            workbook.close()

    @cached_property
    def _saved_quality(self) -> dict[str, tuple[str | None, bool | None]]:
        folder = self.data_directory.parent if self.data_directory.name == "waveforms" else self.data_directory
        report = folder / "I2C_measurement.xlsx"
        if not report.is_file():
            return {}
        workbook = load_workbook(report, read_only=True, data_only=True)
        try:
            if "Waveforms" not in workbook.sheetnames:
                return {}
            rows = workbook["Waveforms"].values
            fields = next(rows, ())
            quality = {}
            for row in rows:
                entry = dict(zip(fields, row))
                state = entry.get("Clipping")
                status = str(entry.get("Status") or "")
                if state is None and "reports clipping" in status.lower():
                    state = True
                quality[entry["Channel"]] = (entry.get("Preamble"), state if isinstance(state, bool) else None)
            return quality
        finally:
            workbook.close()

    @staticmethod
    def _dat_columns(path: Path) -> tuple[str | None, int, int]:
        with path.open(encoding="utf-8-sig") as stream:
            for index, line in enumerate(stream):
                heading = line.strip()
                if not heading or heading.startswith("#"):
                    continue
                labeled = bool(re.fullmatch(r"time\s*(?:\(s\)|\[s\])\s*[,;\t ]\s*"
                                            r"(?:voltage|volts)\s*(?:\(v\)|\[v\])", heading, re.I))
                delimiter = "," if "," in heading else ";" if ";" in heading else None
                if labeled:
                    return delimiter, index + 1, 2
                parts = heading.split(delimiter)
                return delimiter, index, len(parts)
        return None, 0, 0

    def connect(self) -> str:
        available = self.available_channels()
        if not available:
            if any(self.data_directory.glob("ch*_numpy_array.dat")):
                raise ValueError("Legacy waveform exports use pickle. Export a new numeric .npy capture from the source.")
            raise FileNotFoundError("No complete waveform pair found. Select numeric .npy exports or Tektronix ASCII .dat with headers.")
        return f"Local waveform data: {self.data_directory} ({', '.join(available)})"

    def close(self) -> None:
        pass

    def missing_files(self) -> list[Path]:
        return [path for channel in self.channels for path in self._array_paths(channel) if not path.is_file()]

    def available_channels(self) -> list[str]:
        available = []
        for channel in self.channels:
            header, data = self._ascii_paths(channel)
            if all(path.is_file() for path in self._array_paths(channel)):
                available.append(channel)
            elif data.is_file() and (header.is_file() or self._dat_columns(data)[2] == 2):
                available.append(channel)
        return available

    def read_waveform(self, source: str) -> Waveform:
        channel = source.upper()
        if channel not in self.channels:
            raise ValueError(f"Unsupported saved channel: {source}")
        time_path, volts_path = self._array_paths(channel)
        header_path, data_path = self._ascii_paths(channel)
        raw = None
        clipping = None
        if time_path.is_file() and volts_path.is_file():
            def load_numeric(path: Path) -> np.ndarray:
                with path.open("rb") as stream:
                    values = np.load(stream, allow_pickle=False)
                    if not isinstance(values, np.ndarray):
                        values.close()
                    if not isinstance(values, np.ndarray) or values.dtype.kind not in "fiu":
                        raise ValueError(f"{channel}: {path.name} must contain one real numeric array.")
                return values
            axis, volts = (load_numeric(path).astype(float, copy=False) for path in (time_path, volts_path))
            preamble, clipping = self._saved_quality.get(channel, (None, None))
            raw_path = time_path.with_name(f"{channel.lower()}_raw.npy")
            if raw_path.is_file():
                raw = load_numeric(raw_path)
                if raw.shape != volts.shape:
                    raise ValueError(f"{channel}: raw samples do not match the voltage waveform.")
        elif header_path.is_file() and data_path.is_file():
            preamble = header_path.read_text(encoding="ascii")
            try:
                fields = tuple(float(field) for field in preamble.split())
            except ValueError:
                fields = ()
            if len(fields) != 5 or not all(map(math.isfinite, fields)):
                raise ValueError(f"{channel}: expected 5 numeric Tektronix header values.")
            count, interval, _, _, offset = fields
            if count < 3 or count != int(count) or interval <= 0:
                raise ValueError(f"{channel}: invalid Tektronix record length or sample interval.")
            volts = np.loadtxt(data_path, ndmin=1)
            if volts.size != int(count):
                raise ValueError(f"{channel}: expected {int(count)} samples, received {volts.size}.")
            axis = offset + np.arange(int(count)) * interval
        elif data_path.is_file() and self._dat_columns(data_path)[2] == 2:
            delimiter, skip, _ = self._dat_columns(data_path)
            with data_path.open(encoding="utf-8-sig") as stream:
                samples = np.loadtxt(stream, delimiter=delimiter, skiprows=skip, ndmin=2)
            if samples.shape[1] != 2:
                raise ValueError(f"{channel}: expected time (s) and voltage (V) columns.")
            axis, volts = samples.T
            preamble = None
        elif header_path.is_file() or data_path.is_file():
            missing = data_path if header_path.is_file() else header_path
            raise FileNotFoundError(f"{channel}: missing Tektronix waveform file {missing.name}.")
        elif any(self.data_directory.glob(f"{channel.lower()}_*_numpy_array.dat")):
            raise ValueError(f"{channel}: legacy pickle waveform. Export a numeric .npy capture from the source.")
        else:
            raise FileNotFoundError(f"{channel} is not available in {self.data_directory}.")
        _validate_waveform(axis, volts, channel)
        return Waveform(axis, volts, channel, raw=raw, preamble=preamble, clipping=clipping)


class I2CReplaySource(LocalWaveformSource):
    """Replay the versioned I2C handoff through the same waveform interface."""

    def __init__(self, handoff: Path) -> None:
        from ..analysis.i2c_results import I2CProfile

        super().__init__(handoff)
        document = json.loads(handoff.read_text(encoding="utf-8"))
        if document.get("schema_version") != 1:
            raise ValueError("Expected a version 1 I2C handoff.")
        self.profile = I2CProfile.from_dict(document["profile"])
        capture, mapping = document["capture"], document["mapping"]
        if not mapping.get("confirmed") or mapping["scope_id"] != capture["scope_id"]:
            raise ValueError("I2C handoff requires a confirmed mapping for its capture's scope.")
        self.capture_id = capture["capture_id"]
        self.original_run_id = capture["run_id"]
        self.original_scope_info = document["scope_info"]
        self.timing_capture_settings = document.get("scope_timing_capture", {})
        self.original_mapping = mapping
        self.mapping = {signal: value["channel"] for signal, value in mapping["signals"].items()}
        if self.mapping.keys() != {"SCL", "SDA"} or len(set(self.mapping.values())) != 2:
            raise ValueError("I2C handoff requires distinct mapped SCL and SDA channels.")
        self.records = capture["channels"]

    def available_channels(self) -> list[str]:
        return sorted(self.records)

    def read_waveform(self, source: str) -> Waveform:
        record = self.records.get(source)
        if record is None:
            raise FileNotFoundError(f"{source}: missing waveform in the I2C handoff.")
        volts = np.asarray(record["samples_v"], dtype=float)
        time = float(record["t0_s"]) + np.arange(volts.size) * float(record["dt_s"])
        _validate_waveform(time, volts, source)
        return Waveform(time, volts, source, preamble=json.dumps({
            "t0_s": record["t0_s"], "dt_s": record["dt_s"], "unit": "V"
        }))
