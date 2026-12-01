from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import file_digest

from ..core.dependencies import *
from ..core.models import *
from ..instruments.tek_mso64 import LocalWaveformSource, TekMSO64, capture_scope_png
from ..analysis.i2c_timing import I2CDecoder, SignalCleaner, TimingAnalyzer
from ..analysis.plotting import WaveformPlotter
from ..analysis.i2c_results import I2CAnalysis, I2CProfile, METRICS, UNIT_SCALE, analyze
from ..analysis.i2c_uncertainty import TEK_DTA_MODELS, TimingUncertainty

class ExcelReport:
    """Export the same I2C results displayed by the waveform viewer."""

    @staticmethod
    def _link_evidence(cell, destination: Path, evidence: Path) -> None:
        if not cell.value:
            return
        path = (evidence / cell.value).resolve()
        try:
            cell.hyperlink = Path(os.path.relpath(path, destination.resolve().parent)).as_posix()
        except ValueError:
            cell.hyperlink = path.as_uri()
        cell.style = "Hyperlink"

    @staticmethod
    def save_workbook(workbook: Workbook, destination: Path) -> None:
        destination = destination.expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f".{destination.stem}.{uuid.uuid4().hex}.tmp.xlsx")
        try:
            workbook.save(temporary)
            checked = load_workbook(temporary, read_only=True)
            checked.close()
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def write(self, destination: Path, analysis: I2CAnalysis, metadata: dict, evidence: Path) -> None:
        workbook = Workbook()
        summary = workbook.active
        summary.title = "Run"
        for key in ("run_id", "capture_id", "time_utc", "source", "board", "device", "profile_id",
                    "profile_revision", "state", "verdict", "near_limit_count", "capture_error", "decode_reason"):
            summary.append([key, metadata.get(key)])
        if metadata.get("manifest_error"):
            summary.append(["manifest_error", metadata["manifest_error"]])
        manifest = metadata.get("manifest")
        if manifest:
            summary.append(["Manifest", manifest])
            self._link_evidence(summary.cell(summary.max_row, 2), destination, evidence)
        results = workbook.create_sheet("I2C measurement")
        manifest_column = ["Manifest"] if manifest else []
        results.append(["Test", "Signal", "Channel", "Value", "Unit", "Limits", "Verdict",
                        "State", "Reason", "Source", "Marker 1 s", "Marker 2 s",
                        "Marker 1 V", "Marker 2 V", "Image", "Waveform", "Clock waveform",
                        *manifest_column, "Marker 1 channel", "Marker 2 channel", "Bound", "Warning",
                        "DTA note", "Margin event value", "Nominal margin", "DTA RMS", "Warning allowance",
                        "Adjusted margin", "Margin event marker 1 s", "Margin event marker 2 s"])
        for record, item in zip(metadata["results"], analysis.results):
            test, metric = item.test, item.metric
            limits = ", ".join(f"{op} {value:g}" for op, value in test.limits)
            margin = item.timing_margin
            margin_values = [margin.measured, margin.nominal, margin.dta_rms, margin.allowance, margin.adjusted,
                             margin.cursor_start_s, margin.cursor_end_s] if margin else []
            results.append([test.test_id, METRICS[test.method][0], item.channel,
                            metric.value * UNIT_SCALE[test.unit] if metric.value is not None else None,
                            test.unit, limits, item.verdict, record["state"], item.reason or record["image_reason"],
                            test.source, metric.cursor_start, metric.cursor_end, metric.horizontal_level,
                            metric.reference_level, record["image"], record["waveform"],
                            record["clock_waveform"], *([manifest] if manifest else []), *item.marker_channels,
                            metric.bound, item.warning, item.timing_margin_note, *margin_values])
            for column in range(15, 18 + len(manifest_column)):
                self._link_evidence(results.cell(results.max_row, column), destination, evidence)
            colors = {"PASS": "C6EFCE", "FAIL": "FFC7CE", "INCONCLUSIVE": "FFF2CC"}
            verdict_color = "FFF2CC" if item.near_limit else colors[item.verdict]
            results.cell(results.max_row, 7).fill = PatternFill("solid", fgColor=verdict_color)
        decoded = workbook.create_sheet("Decode")
        decoded.append(["Segment", "Field", "Value", "Start s", "End s", "Complete"])
        for event in analysis.events:
            decoded.append([event.segment, event.kind, event.label, event.start, event.end, event.complete])
        channels = workbook.create_sheet("Waveforms")
        channels.append(["Channel", "Time (s)", "Voltage (V)", "Raw samples", "Preamble", "Status", "Clipping"])
        for source in sorted(metadata["channels"].keys() | metadata["channel_errors"].keys()):
            files = metadata["channels"].get(source, {})
            channels.append([source, *(files.get(name, {}).get("file") for name in ("time", "volts", "raw")),
                             files.get("preamble"), metadata["channel_errors"].get(source), files.get("clipping")])
            for column in (2, 3, 4):
                self._link_evidence(channels.cell(channels.max_row, column), destination, evidence)
        setup = workbook.create_sheet("Setup")
        setup.append(["Section", "Field", "Value"])

        def add_fields(section: str, prefix: str, value) -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    add_fields(section, f"{prefix}.{key}" if prefix else key, item)
            elif isinstance(value, (tuple, list)):
                for index, item in enumerate(value, start=1):
                    add_fields(section, f"{prefix}[{index}]", item)
            elif value is not None:
                setup.append([section, prefix, value])

        for section in ("profile", "mapping", "applied_custom_specs", "scope_settings", "scope_timing_capture", "timing_uncertainty",
                        "origin_scope_info", "origin_mapping"):
            add_fields(section, "", metadata.get(section))
        if metadata.get("transcript"):
            transcript = workbook.create_sheet("Transcript")
            transcript.append(["Event", "Text"])
            for entry in metadata["transcript"]:
                transcript.append([entry["kind"], entry["text"]])
        for sheet in workbook:
            sheet.freeze_panes = "A2"
            for column in sheet.columns:
                sheet.column_dimensions[column[0].column_letter].width = min(55, max(14, max(
                    len(str(cell.value or "")) for cell in column) + 2))
            for cell in sheet[1]:
                cell.font = Font(bold=True)
            for row in sheet.iter_rows(min_row=2):
                for cell in row:
                    if cell.data_type == "f":
                        cell.data_type = "s"
        self.save_workbook(workbook, destination)


class MeasurementRunner:
    def __init__(self, scope: TekMSO64, output_dir: Path, status: Callable[[str], None],
                 custom_specs: dict[str, dict[str, tuple[str, float]]] | None = None, *,
                 save_manifest: bool = False, timing_uncertainty: TimingUncertainty | None = None) -> None:
        self.scope, self.output_dir, self.status = scope, output_dir, status
        self.custom_specs = {driver: dict(specs) for driver, specs in (custom_specs or {}).items()}
        self.save_manifest = save_manifest
        self.timing_uncertainty = timing_uncertainty

    @staticmethod
    def _timing_voltage_thresholds(cleaner: SignalCleaner,
                                   driver_specs: dict[str, tuple[str, float]]) -> tuple[float, float]:
        """Resolve I2C timing levels from custom VIL/VIH or nominal VDD.

        Falling Ringback is the report's VIL_max field; Rising Ringback is
        VIH_min.  When either field is customized, it is an absolute voltage
        threshold for waveform timing, not merely a pass/fail report limit.
        """
        vdd = MeasurementRunner._nominal_vdd(cleaner)
        vil = driver_specs.get("fall_ringback", ("<=", .3 * vdd))[1]
        vih = driver_specs.get("rise_ringback", (">=", .7 * vdd))[1]
        try:
            vil, vih = float(vil), float(vih)
        except (TypeError, ValueError) as error:
            raise ValueError("Custom Falling/Rising Ringback values must be numeric voltages.") from error
        if not (np.isfinite(vil) and np.isfinite(vih) and vil < vih):
            raise ValueError("I2C custom thresholds require Falling Ringback (VIL) < Rising Ringback (VIH).")
        return vil, vih

    def run(self, channels: list[ChannelConfig], *, profile: I2CProfile | None = None,
            cancel: threading.Event | None = None, transcript: list[dict[str, str]] | None = None,
            capture_error: Exception | None = None) -> Path:
        cancel = cancel if cancel is not None else threading.Event()
        profile = profile or getattr(self.scope, "profile", None)
        output = self.output_dir.expanduser()
        run_id = uuid.uuid4().hex
        directory = output / f"run-{run_id}"
        live = isinstance(self.scope, TekMSO64)
        waveforms: dict[str, Waveform] = {}
        errors: dict[str, str] = {}
        capture_id = getattr(self.scope, "capture_id", None) or uuid.uuid4().hex
        settings = {}
        timing_capture = {}
        uncertainty = self.timing_uncertainty or (profile.timing_uncertainty if profile else None)
        sources = sorted({channel.source for channel in channels})
        if isinstance(self.scope, LocalWaveformSource):
            timing_capture = self.scope.timing_capture_settings
        if uncertainty is None and (live or timing_capture):
            uncertainty = TimingUncertainty(mode="auto")

        self.status("Waiting for a new scope acquisition…" if live else "Loading mapped waveform channels…")
        with self.scope.io_lock if live else nullcontext():
            if live and capture_error is None:
                try:
                    capture_id = self.scope.wait_for_capture(cancel)
                except (OSError, ValueError, RuntimeError, pyvisa.errors.VisaIOError) as error:
                    capture_error = error
                settings = dict(self.scope.capture_settings)
            for source in sources:
                if capture_error:
                    errors[source] = str(capture_error)
                    continue
                if cancel.is_set():
                    errors[source] = "Capture stopped before this channel was read."
                    continue
                try:
                    waveforms[source] = self.scope.read_waveform(source)
                    if live:
                        waveforms[source].clipping = self.scope._scope_channel_clipping(source)
                except (OSError, RuntimeError, ValueError, pyvisa.errors.VisaIOError) as error:
                    errors[source] = str(error)
            if live and capture_error is None:
                try:
                    if uncertainty and uncertainty.mode == "auto" and waveforms and not cancel.is_set():
                        model = self.scope.model_from_identity(self.scope.identity)
                        timing_capture = {"model": model}
                        if model in TEK_DTA_MODELS:
                            timing_capture = self.scope.read_timing_capture_settings(sorted(waveforms))
                    self.scope.verify_saved_capture(capture_id)
                except (OSError, RuntimeError, pyvisa.errors.VisaIOError) as error:
                    capture_error = error
                    errors.update({source: str(error) for source in waveforms})
                finally:
                    self.scope.capture_id = None

        self.status("Evaluating I2C tests and saving evidence…")
        valid = {source: waveform for source, waveform in waveforms.items() if source not in errors}
        if uncertainty and uncertainty.mode == "auto":
            uncertainty = uncertainty.resolve_auto(timing_capture, sources)
        analysis = analyze(channels, valid, profile=profile, custom_specs=self.custom_specs, errors=errors,
                           timing_uncertainty=uncertainty)
        self.viewer_analysis = analysis
        self.viewer_waveforms = waveforms
        self.viewer_values = {}
        for item in analysis.results:
            if item.channel:
                self.viewer_values.setdefault(item.channel, {})[METRICS[item.test.method][0]] = item.metric
        directory.mkdir(parents=True, exist_ok=False)
        waveform_directory = directory / "waveforms"
        waveform_directory.mkdir()
        image_directory = directory / "images"
        image_directory.mkdir()
        files = {}
        for source, waveform in waveforms.items():
            files[source] = {}
            arrays = [("time", waveform.time), ("volts", waveform.volts)]
            if waveform.raw is not None:
                arrays.append(("raw", waveform.raw))
            for name, array in arrays:
                filename = f"{source.lower()}_{name}.npy"
                path = waveform_directory / filename
                np.save(path, array, allow_pickle=False)
                entry = {"file": path.relative_to(directory).as_posix()}
                if self.save_manifest:
                    with path.open("rb") as stream:
                        entry["sha256"] = file_digest(stream, "sha256").hexdigest()
                files[source][name] = entry
            files[source]["preamble"] = waveform.preamble
            files[source]["clipping"] = waveform.clipping

        recorded = []
        for index, item in enumerate(analysis.results, start=1):
            image = None
            reason = "No valid measurement for an evidence image."
            if item.metric.value is not None and item.channel in waveforms:
                image_path = image_directory / f"test-{index:03d}.png"
                source = item.channel
                try:
                    if item.clock_channel:
                        clock = item.clock_channel
                        WaveformPlotter.save_pair(waveforms[clock], analysis.cleaners[clock], waveforms[source],
                                                  analysis.cleaners[source], item.metric, image_path, source,
                                                  marker_channels=item.marker_channels)
                    else:
                        WaveformPlotter.save(waveforms[source], analysis.cleaners.get(source), item.metric, image_path)
                    image = image_path.relative_to(directory).as_posix()
                    reason = ""
                except (OSError, ValueError, RuntimeError) as error:
                    reason = f"Could not save evidence image: {error}"
            record = asdict(item)
            state = "Completed"
            if item.metric.value is None:
                state = "Stopped" if cancel.is_set() else "Error" if capture_error else "Completed"
            record.update(image=image, image_reason=reason, state=state, marker_channels=item.marker_channels,
                          warning=item.warning,
                          waveform=files.get(item.channel, {}).get("volts", {}).get("file"),
                          clock_waveform=files.get(item.clock_channel, {}).get("volts", {}).get("file"))
            recorded.append(record)
        evidence = dict(schema_version=1, run_id=run_id, capture_id=capture_id,
                        time_utc=datetime.now(timezone.utc).isoformat(),
                        source=getattr(self.scope, "identity", "") or str(getattr(self.scope, "data_directory", "Local capture")),
                        board=profile.board if profile else None,
                        device=profile.device if profile else None, profile_id=profile.profile_id if profile else None,
                        profile_revision=profile.revision if profile else None,
                        profile=asdict(profile) if profile else None, mapping=[asdict(channel) for channel in channels],
                        applied_custom_specs=self.custom_specs if profile is None else {},
                        origin_run_id=getattr(self.scope, "original_run_id", None),
                        origin_scope_info=getattr(self.scope, "original_scope_info", None),
                        origin_mapping=getattr(self.scope, "original_mapping", None),
                        scope_settings=settings, transcript=list(transcript or []),
                        scope_timing_capture=timing_capture,
                        timing_uncertainty=asdict(uncertainty) if uncertainty else None,
                        state="Stopped" if cancel.is_set() else "Error" if capture_error else "Completed",
                        capture_error=str(capture_error) if capture_error else None,
                        verdict="INCONCLUSIVE" if cancel.is_set() and analysis.verdict == "PASS" else analysis.verdict,
                        near_limit_count=sum(item.near_limit for item in analysis.results),
                        channels=files, channel_errors=errors, decode_reason=analysis.decode_reason,
                        events=[asdict(event) for event in analysis.events], results=recorded)
        if self.save_manifest:
            pending = directory / "manifest.json.tmp"
            try:
                pending.write_text(json.dumps(evidence, indent=2, allow_nan=False), encoding="utf-8")
                pending.replace(directory / "manifest.json")
                evidence["manifest"] = "manifest.json"
            except (OSError, ValueError) as error:
                evidence["manifest_error"] = str(error)
                LOG.warning("Could not save optional manifest for run %s: %s", run_id, error)
            finally:
                try:
                    pending.unlink(missing_ok=True)
                except OSError as error:
                    LOG.warning("Could not remove temporary manifest %s: %s", pending, error)
        report = directory / "I2C_measurement.xlsx"
        self.last_run = (analysis, evidence, report)
        try:
            self.export_report(report)
        except OSError as error:
            raise OSError(f"Excel export failed. Run evidence is saved in {directory}. {error}") from error
        return report

    def export_report(self, destination: Path) -> None:
        analysis, evidence, report = self.last_run
        ExcelReport().write(destination, analysis, evidence, report.parent)

    @staticmethod
    def _nominal_vdd(cleaner: SignalCleaner) -> float:
        """Round the robust, settled High rail to the closest common I2C VDD."""
        _, observed_high = cleaner.rail_levels()
        return min(COMMON_VDD_VOLTS, key=lambda rail: abs(rail - observed_high))

    @staticmethod
    def _master_decode_sources(channels: list[ChannelConfig]) -> tuple[str, str]:
        def source_for(line: str) -> str | None:
            return next((channel.source for channel in channels
                         if channel.driver.upper() == "MASTER" and channel.line.upper() == line), None)
        scl_source, sda_source = source_for("SCL"), source_for("SDA")
        if scl_source is None or sda_source is None:
            raise ValueError("Decode requires one enabled Master SCL row and one enabled Master SDA row.")
        if scl_source == sda_source:
            raise ValueError("Master SCL and Master SDA must be assigned to different scope channels.")
        return scl_source, sda_source



class I3CReport:
    """Write the Open-Drain / Push-Pull layout of I3C_measurement.xlsx.

    The supplied spreadsheet is a presentation example, not executable
    instructions.  This writer recreates its timing columns and adds a Result
    column so the generated artifact has the same pass/fail behaviour as the
    I2C report.
    """

    HEADERS = (
        ("Frequence\n(MHz)", "frequency", ""),
        ("High Time\n(ns)", "high", "≥"), ("Low Time\n(ns)", "low", "≥"),
        ("Overshoot (VIH_MAX)\n(V)", "overshoot", "≤"),
        ("Rising Ringback (VIH_MIN)\n(V)", "rise_ringback", "≥"),
        ("Undershoot (VIL_MIN)\n(V)", "undershoot", "≥"),
        ("Falling Ringback (VIL_MAX)\n(V)", "fall_ringback", "≤"),
        ("Rise Time\n(ns)", "rise", "≤"), ("Fall Time\n(ns)", "fall", "≤"),
        ("TSU:STA\n(ns)", "su_sta", "≥"), ("THD:STA\n(ns)", "hd_sta", "≥"),
        ("TSU:STO\n(ns)", "su_sto", "≥"),
    )

    def write(self, destination: Path, channels: list[I3CChannelConfig], address: str,
              values: dict[str, dict[str, dict[str, Metric]]],
              custom_specs: dict[str, dict[str, tuple[str, float]]] | None = None) -> None:
        custom_specs = {driver: dict(specs) for driver, specs in (custom_specs or {}).items()}
        wb = Workbook(); ws = wb.active; ws.title = "I3C measurement"
        thin = Side(style="thin", color="808080")
        title_fill = PatternFill("solid", fgColor="1F4E78")
        header_fill = PatternFill("solid", fgColor="D9EAF7")
        phase_fill = PatternFill("solid", fgColor="BDD7EE")
        pass_font, fail_font = Font(color="008000"), Font(color="C00000")
        pass_fill, fail_fill = PatternFill("solid", fgColor="C6EFCE"), PatternFill("solid", fgColor="FFC7CE")
        for cell, label in ((1, "Signal Name"), (2, "Probe Location"), (3, "Address")):
            ws.merge_cells(start_row=1, start_column=cell, end_row=2, end_column=cell)
            ws.cell(1, cell, label)
        col = 4
        for title, _, operator in self.HEADERS:
            ws.merge_cells(start_row=1, start_column=col, end_row=1, end_column=col + 1)
            ws.cell(1, col, title)
            ws.cell(2, col, f"Spec ({operator})" if operator else "Spec")
            ws.cell(2, col + 1, "Measure")
            col += 2
        for title, key in (("THD:DAT\n(ns)", "hd_dat"), ("TSU:DAT\n(ns)", "su_dat")):
            ws.merge_cells(start_row=1, start_column=col, end_row=1, end_column=col + 2)
            ws.cell(1, col, title)
            ws.cell(2, col, "Spec (≥)")
            ws.cell(2, col + 1, "BIT0")
            ws.cell(2, col + 2, "BIT1")
            col += 3
        for title, key, operator in (("TSLPR\n(ns)", "slpr", "≤"), ("VSLPR_PK2PK\n(mV)", "vslpr", "≤")):
            ws.merge_cells(start_row=1, start_column=col, end_row=1, end_column=col + 1)
            ws.cell(1, col, title)
            ws.cell(2, col, f"Spec ({operator})")
            ws.cell(2, col + 1, "Measure")
            col += 2
        ws.merge_cells(start_row=1, start_column=col, end_row=2, end_column=col)
        ws.cell(1, col, "Result")

        def rules(spec: I3CSpec, vdd: float | None) -> dict[str, tuple[str, float] | None]:
            # Table 46 limits are VIL <= 0.3VDD and VIH >= 0.7VDD.  The
            # four amplitude checks retain the conventions already used by
            # the I2C tool and the supplied report format.
            high = vdd if vdd else 1.8
            return {
                "frequency": ("<=", spec.clock_max_hz / 1e6), "high": (">=", spec.high_min * 1e9),
                "low": (">=", spec.low_min * 1e9), "overshoot": ("<=", high + .3),
                "rise_ringback": (">=", .7 * high), "undershoot": (">=", -.3),
                "fall_ringback": ("<=", .3 * high), "rise": ("<=", spec.rise_fall_max * 1e9),
                "fall": ("<=", spec.rise_fall_max * 1e9), "su_sta": None, "hd_sta": None,
                "su_sto": None, "hd_dat": (">=", spec.data_setup_min * 1e9),
                "su_dat": (">=", spec.data_setup_min * 1e9), "slpr": ("<=", 2.6), "vslpr": ("<=", 150.0),
            }

        multiplier = {"frequency": 1e-6, "high": 1e9, "low": 1e9, "rise": 1e9, "fall": 1e9,
                      "su_sta": 1e9, "hd_sta": 1e9, "su_sto": 1e9, "hd_dat": 1e9, "su_dat": 1e9,
                      "slpr": 1e9, "vslpr": 1e3}
        row = 3
        for phase_name, spec in (("I3C Open Drain Phase", I3C_OPEN_DRAIN), ("I3C Push Pull Phase", I3C_PUSH_PULL)):
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=col)
            ws.cell(row, 1, phase_name); ws.cell(row, 1).fill = phase_fill; ws.cell(row, 1).font = Font(bold=True)
            row += 1
            for channel in channels:
                ws.cell(row, 1, channel.label); ws.cell(row, 2, channel.location)
                ws.cell(row, 3, address)
                channel_values = values.get(phase_name, {}).get(channel.source, {})
                vdd = channel_values.get("vdd")
                rule_map = rules(spec, vdd.value if vdd and vdd.value is not None else None)
                # Controller/Target entries only replace values deliberately
                # supplied by the user; blank custom cells keep Table 49/50.
                rule_map.update(custom_specs.get(channel.driver.title(), {}))
                outcomes: list[bool] = []
                current_col = 4
                for _, key, _ in self.HEADERS:
                    metric = channel_values.get(key)
                    rule = rule_map[key]
                    not_applicable = ((channel.line.upper() == "SDA" and key in {"frequency", "high", "low", "slpr", "vslpr"}) or
                                      (channel.line.upper() == "SCL" and key in {"su_sta", "hd_sta", "su_sto", "hd_dat", "su_dat"}))
                    ws.cell(row, current_col, None if not_applicable or rule is None else f"{rule[1]:g}")
                    if metric and metric.value is not None and not not_applicable:
                        measured = metric.value * multiplier.get(key, 1.0)
                        ws.cell(row, current_col + 1, measured)
                        # fSCL identifies the mode but is not a row Pass/Fail gate.
                        if rule is not None and key != "frequency":
                            passed = measured <= rule[1] if rule[0] == "<=" else measured >= rule[1]
                            ws.cell(row, current_col + 1).font = pass_font if passed else fail_font
                            outcomes.append(passed)
                    current_col += 2
                for timing_key in ("hd_dat", "su_dat"):
                    rule = rule_map[timing_key]
                    not_applicable = channel.line.upper() == "SCL"
                    ws.cell(row, current_col, None if not_applicable or rule is None else f"{rule[1]:g}")
                    for bit in (0, 1):
                        metric = channel_values.get(f"{timing_key}_bit{bit}")
                        if metric and metric.value is not None and not not_applicable:
                            measured = metric.value * 1e9
                            ws.cell(row, current_col + bit + 1, measured)
                            if rule is not None:
                                passed = measured <= rule[1] if rule[0] == "<=" else measured >= rule[1]
                                ws.cell(row, current_col + bit + 1).font = pass_font if passed else fail_font
                                outcomes.append(passed)
                    current_col += 3
                for key in ("slpr", "vslpr"):
                    metric, rule = channel_values.get(key), rule_map[key]
                    not_applicable = channel.line.upper() == "SDA"
                    ws.cell(row, current_col, None if not_applicable or rule is None else f"{rule[1]:g}")
                    if metric and metric.value is not None and not not_applicable:
                        measured = metric.value * multiplier[key]
                        ws.cell(row, current_col + 1, measured)
                        if rule is not None:
                            passed = measured <= rule[1] if rule[0] == "<=" else measured >= rule[1]
                            ws.cell(row, current_col + 1).font = pass_font if passed else fail_font
                            outcomes.append(passed)
                    current_col += 2
                result = ws.cell(row, col)
                result.value = "Pass" if outcomes and all(outcomes) else ("Fail" if outcomes else "N/A")
                if outcomes:
                    result.fill = pass_fill if all(outcomes) else fail_fill
                    result.font = pass_font if all(outcomes) else fail_font
                row += 1
        for cells in ws.iter_rows():
            for cell in cells:
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
        for item_row in range(4, row):
            if ws.cell(item_row, 1).value and not str(ws.cell(item_row, 1).value).startswith("I3C "):
                ws.cell(item_row, 1).alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        for cell in ws[1]: cell.fill, cell.font = title_fill, Font(color="FFFFFF", bold=True)
        for cell in ws[2]: cell.fill, cell.font = header_fill, Font(bold=True)
        ws.row_dimensions[1].height, ws.row_dimensions[2].height = 44, 32
        for item_col in range(1, col + 1): ws.column_dimensions[get_column_letter(item_col)].width = 13
        ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 30, 18
        for item_col in range(11, 19): ws.column_dimensions[get_column_letter(item_col)].width = 20
        ws["A1"].comment = Comment("I3C v1.2 electrical timing: Tables 49 and 50.", "I3C tool")
        ExcelReport.save_workbook(wb, destination)


class I3CMeasurementRunner:
    """Analyze a captured I3C SDR frame without applying I2C's 50 ns filter."""

    def __init__(self, scope: TekMSO64, output_dir: Path, status: Callable[[str], None],
                 custom_specs: dict[str, dict[str, tuple[str, float]]] | None = None) -> None:
        self.scope, self.output_dir, self.status = scope, output_dir, status
        self.custom_specs = {driver: dict(specs) for driver, specs in (custom_specs or {}).items()}

    @staticmethod
    def _decode_sources(channels: list[I3CChannelConfig]) -> tuple[str, str]:
        def source(line: str) -> str | None:
            return next((item.source for item in channels if item.driver.upper() in {"CONTROLLER", "MASTER"}
                         and item.line.upper() == line), None)
        scl, sda = source("SCL"), source("SDA")
        if not scl or not sda or scl == sda:
            raise ValueError("I3C decode requires Controller SCL and Controller SDA on different channels.")
        return scl, sda

    @staticmethod
    def _phase_bounds(cleaner: SignalCleaner) -> dict[str, tuple[float, float]]:
        """Find broad OD/PP groups from SCL periods; retain only useful spans."""
        rises = [edge.time for edge in cleaner.edges() if edge.direction == "rise"]
        if len(rises) < 3:
            return {}
        groups: dict[bool, list[tuple[float, float]]] = {True: [], False: []}
        start = rises[0]; previous_kind: bool | None = None
        for left, right in zip(rises, rises[1:]):
            # OD setup cycles are typically >= 200 ns; SDR PP is 80 ns at
            # 12.5 MHz.  160 ns safely separates the two spec regions.
            kind = (right - left) < 160e-9
            if previous_kind is None:
                previous_kind, start = kind, left
            elif kind != previous_kind:
                groups[previous_kind].append((start, left))
                start, previous_kind = left, kind
        if previous_kind is not None: groups[previous_kind].append((start, rises[-1]))
        result: dict[str, tuple[float, float]] = {}
        for is_pp, candidates in groups.items():
            useful = [item for item in candidates if item[1] - item[0] >= 2 * cleaner.waveform.dt]
            if useful:
                result["I3C Push Pull Phase" if is_pp else "I3C Open Drain Phase"] = max(useful, key=lambda item: item[1] - item[0])
        return result

    @staticmethod
    def _segment(waveform: Waveform, bounds: tuple[float, float]) -> Waveform:
        start, end = bounds; margin = max(waveform.dt * 4, (end - start) * .03)
        use = (waveform.time >= start - margin) & (waveform.time <= end + margin)
        return Waveform(waveform.time[use], waveform.volts[use], waveform.source)

    @staticmethod
    def _slpr_metrics(cleaner: SignalCleaner) -> dict[str, Metric]:
        falls = [edge for edge in cleaner.edges() if edge.direction == "fall"]
        rises = [edge for edge in cleaner.edges() if edge.direction == "rise"]
        intervals = [(fall.time, next((rise.time for rise in rises if rise.time > fall.time), None)) for fall in falls]
        intervals = [(start, end) for start, end in intervals if end is not None]
        if not intervals: return {"slpr": Metric("TSLPR", None, "s"), "vslpr": Metric("VSLPR peak-to-peak", None, "V")}
        low = min(intervals, key=lambda item: item[1] - item[0])
        p2p: list[tuple[float, float, float]] = []
        for start, end in intervals:
            selected = cleaner.waveform.volts[(cleaner.waveform.time >= start) & (cleaner.waveform.time <= end)]
            if selected.size: p2p.append((float(np.ptp(selected)), start, end))
        peak = max(p2p, default=(None, None, None), key=lambda item: -1 if item[0] is None else item[0])
        return {"slpr": Metric("TSLPR", low[1] - low[0], "s", low[0], low[1]),
                "vslpr": Metric("VSLPR peak-to-peak", peak[0], "V", peak[1], peak[2])}

    def run(self, channels: list[I3CChannelConfig]) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        scl_source, sda_source = self._decode_sources(channels)
        self.status("Downloading I3C waveform records from the scope…")
        waveforms = {source: self.scope.read_waveform(source) for source in sorted({channel.source for channel in channels})}
        # Unlike I2C, 32 ns PP pulses are valid. Disable run-length filtering
        # explicitly while retaining threshold hysteresis.
        cleaners = {source: SignalCleaner(waveform, glitch_seconds=NO_GLITCH_FILTER_SECONDS)
                    for source, waveform in waveforms.items()}
        address, bits, frame_start, frame_stop = I2CDecoder(cleaners[scl_source], cleaners[sda_source]).decode()
        phases = self._phase_bounds(cleaners[scl_source])
        if not phases:
            frequency = TimingAnalyzer(cleaners[scl_source]).signal_metrics()["frequency"].value or 0.0
            phases["I3C Push Pull Phase" if frequency > 5e6 else "I3C Open Drain Phase"] = (frame_start, frame_stop)
        address_dir = self.output_dir / address.replace("0x", "i3c_target_")
        address_dir.mkdir(exist_ok=True)
        self.status(f"Decoded I3C target {address}; detected {', '.join(phases)}.")
        phase_values: dict[str, dict[str, dict[str, Metric]]] = {}
        phase_waveforms: dict[str, dict[str, Waveform]] = {}
        for phase_name, bounds in phases.items():
            phase_waveforms[phase_name] = {source: self._segment(waveform, bounds) for source, waveform in waveforms.items()}
            phase_cleaners = {source: SignalCleaner(waveform, glitch_seconds=NO_GLITCH_FILTER_SECONDS)
                              for source, waveform in phase_waveforms[phase_name].items()}
            phase_values[phase_name] = {}
            scl_by_driver = {item.driver: item.source for item in channels if item.line.upper() == "SCL"}
            for channel in channels:
                cleaner = phase_cleaners[channel.source]
                driver_specs = self.custom_specs.get(channel.driver.title(), {})
                metrics = TimingAnalyzer(cleaner).signal_metrics(
                    voltage_thresholds=MeasurementRunner._timing_voltage_thresholds(cleaner, driver_specs))
                metrics["vdd"] = Metric("Nominal VDD", MeasurementRunner._nominal_vdd(cleaner), "V")
                metrics.update(self._slpr_metrics(phase_cleaners[channel.source]))
                if channel.line.upper() == "SDA":
                    local_scl = scl_by_driver.get(channel.driver, scl_source)
                    metrics.update(TimingAnalyzer(phase_cleaners[channel.source]).i2c_metrics(
                        phase_cleaners[local_scl], phase_cleaners[channel.source]))
                phase_values[phase_name][channel.source] = metrics
        if getattr(self.scope, "supports_hardcopy", True):
            self.status("Placing I3C measurement cursors and saving scope captures…")
            capture_dir = address_dir / "scope_captures"
            capture_dir.mkdir(exist_ok=True)
            captured: set[str] = set()
            for phase_name, source_metrics in phase_values.items():
                if not getattr(self.scope, "supports_hardcopy", False):
                    break
                phase_tag = "OD" if "Open" in phase_name else "PP"
                for source, metrics in source_metrics.items():
                    if not getattr(self.scope, "supports_hardcopy", False):
                        break
                    for metric in metrics.values():
                        if metric.cursor_start is None or metric.cursor_end is None:
                            continue
                        capture_key = f"{phase_tag}_{source}_{metric.name}"
                        if capture_key in captured:
                            continue
                        captured.add(capture_key)
                        filename = re.sub(r"[^A-Za-z0-9_.-]+", "_", capture_key) + ".png"
                        if not capture_scope_png(self.scope, metric.cursor_start, metric.cursor_end,
                                                 metric.horizontal_level, capture_dir / filename, capture_key):
                            self.status("Scope PNG capture unavailable; continuing with local plots.")
                            break
        plots_dir = address_dir / "plots"; plots_dir.mkdir(exist_ok=True)
        WaveformPlotter.save_general(waveforms, plots_dir / "general_4_channels.png")
        WaveformPlotter.save_i2c_decode(waveforms[scl_source], cleaners[scl_source], waveforms[sda_source], cleaners[sda_source],
                                        address, bits, frame_start, frame_stop, plots_dir / "general_i3c_decode.png", protocol="I3C")
        protocol_keys = {"su_sta", "hd_sta", "su_sto", "hd_dat", "su_dat",
                         "hd_dat_bit0", "hd_dat_bit1", "su_dat_bit0", "su_dat_bit1"}
        amplitude_keys = {"overshoot", "rise_ringback", "undershoot", "fall_ringback"}
        for phase_name, source_metrics in phase_values.items():
            safe_phase = "open_drain" if "Open" in phase_name else "push_pull"
            phase_cleaners = {source: SignalCleaner(waveform, glitch_seconds=NO_GLITCH_FILTER_SECONDS)
                              for source, waveform in phase_waveforms[phase_name].items()}
            scl_by_driver = {item.driver: item.source for item in channels if item.line.upper() == "SCL"}
            for channel in channels:
                for key, metric in source_metrics[channel.source].items():
                    if key == "vdd" or metric.value is None: continue
                    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", metric.name)
                    output = plots_dir / f"{safe_phase}_{channel.source}_{name}.png"
                    if key in protocol_keys and channel.line.upper() == "SDA":
                        local_scl = scl_by_driver.get(channel.driver, scl_source)
                        WaveformPlotter.save_pair(phase_waveforms[phase_name][local_scl], phase_cleaners[local_scl],
                                                  phase_waveforms[phase_name][channel.source], phase_cleaners[channel.source],
                                                  metric, output, channel.driver)
                    else:
                        WaveformPlotter.save(phase_waveforms[phase_name][channel.source], phase_cleaners[channel.source], metric, output)
                        if key in amplitude_keys:
                            WaveformPlotter.save_amplitude_zoom(phase_waveforms[phase_name][channel.source],
                                                                phase_cleaners[channel.source], metric,
                                                                plots_dir / f"{safe_phase}_{channel.source}_{name}_zoom.png")
        report = address_dir / f"I3C_measurement_{address}.xlsx"
        I3CReport().write(report, channels, address, phase_values, self.custom_specs)
        self.viewer_waveforms, self.viewer_values = waveforms, next(iter(phase_values.values()), {})
        return report


class SPIDecoder:
    """Infer standard 4-wire SPI mode from CS, CLK and data transition timing."""

    def __init__(self, clk: SignalCleaner, cs: SignalCleaner, data: SignalCleaner) -> None:
        self.clk, self.cs, self.data = clk, cs, data

    def decode(self) -> tuple[int, tuple[float, float], list[Edge], list[Edge]]:
        cs_falls = [edge for edge in self.cs.edges() if edge.direction == "fall"]
        if not cs_falls:
            raise ValueError("SPI decode requires an active-low CS falling edge.")
        start = cs_falls[0]
        stop = next((edge for edge in self.cs.edges() if edge.direction == "rise" and edge.index > start.index), None)
        if stop is None:
            raise ValueError("SPI decode requires a CS rising edge after the transfer.")
        cpol = int(self.clk.logic_at(max(0, start.index - 1)))
        clock_edges = [edge for edge in self.clk.edges() if start.time < edge.time < stop.time]
        leading = [edge for edge in clock_edges if (edge.direction == "fall") == bool(cpol)]
        trailing = [edge for edge in clock_edges if edge not in leading]
        data_edges = [edge for edge in self.data.edges() if start.time < edge.time < stop.time]
        if data_edges and leading and trailing:
            def distance(edges: list[Edge]) -> float:
                return float(np.median([min(abs(edge.time - clock.time) for clock in edges) for edge in data_edges]))
            # CPHA=0 data changes around trailing edges; CPHA=1 around leading.
            cpha = int(distance(leading) < distance(trailing))
        else:
            cpha = 0
        return 2 * cpol + cpha, (start.time, stop.time), leading, trailing


class SPIReport:
    HEADERS = (("Frequency\n(MHz)", "frequency", "≤"), ("High time\n(ns)", "high", "≥"),
               ("Low time\n(ns)", "low", "≥"), ("Rising Ringback\n(V)", "rise_ringback", "≥"),
               ("Falling Ringback\n(V)", "fall_ringback", "≤"), ("Overshoot\n(V)", "overshoot", "≤"),
               ("Undershoot\n(V)", "undershoot", "≥"), ("Clock rise slew\n(V/ns)", "rise_slew", "≥"),
               ("Clock fall slew\n(V/ns)", "fall_slew", "≥"), ("CS setup\n(ns)", "cs_setup", "≥"),
               ("CS hold\n(ns)", "cs_hold", "≥"), ("Data setup\n(ns)", "data_setup", "≥"),
               ("Data hold\n(ns)", "data_hold", "≥"))

    def write(self, destination: Path, channels: list[SPIChannelConfig], mode: int,
              values: dict[str, dict[str, Metric]], custom_specs: dict[str, dict[str, tuple[str, float]]],
              protocol: str = "SPI", default_rules: dict[str, dict[str, tuple[str, float]]] | None = None) -> None:
        wb = Workbook(); ws = wb.active; ws.title = f"{protocol} measurement"
        thin = Side(style="thin", color="808080"); title = PatternFill("solid", fgColor="1F4E78"); header = PatternFill("solid", fgColor="D9EAF7")
        ok_font, bad_font = Font(color="008000"), Font(color="C00000"); ok_fill, bad_fill = PatternFill("solid", fgColor="C6EFCE"), PatternFill("solid", fgColor="FFC7CE")
        for col, label in ((1, "Signal Name"), (2, "Scope"), (3, "Measure point")):
            ws.merge_cells(start_row=1, start_column=col, end_row=2, end_column=col); ws.cell(1, col, label)
        col = 4
        for label, _, op in self.HEADERS:
            ws.merge_cells(start_row=1, start_column=col, end_row=1, end_column=col + 1); ws.cell(1, col, label)
            ws.cell(2, col, f"Spec ({op})"); ws.cell(2, col + 1, "Measure"); col += 2
        ws.merge_cells(start_row=1, start_column=col, end_row=2, end_column=col); ws.cell(1, col, "Result")
        default = {"frequency": ("<=", 66.), "high": (">=", 7.5), "low": (">=", 7.5),
                   "rise_ringback": (">=", 2.), "fall_ringback": ("<=", .8), "overshoot": ("<=", 3.6),
                   "undershoot": (">=", -.3), "rise_slew": (">=", .1), "fall_slew": (">=", .1),
                   "cs_setup": (">=", 3.), "cs_hold": (">=", 3.), "data_setup": (">=", 2.), "data_hold": (">=", 0.)}
        scale = {"frequency": 1e-6, "high": 1e9, "low": 1e9, "cs_setup": 1e9, "cs_hold": 1e9, "data_setup": 1e9, "data_hold": 1e9}
        for row, channel in enumerate(channels, 3):
            ws.cell(row, 1, channel.label); ws.cell(row, 2, channel.source); ws.cell(row, 3, channel.location)
            direction = getattr(channel, "direction", "Read" if channel.signal == "MISO" else "Write")
            rules = dict((default_rules or {}).get(direction, default)); rules.update(custom_specs.get(direction, {}))
            outcomes: list[bool] = []; current = 4
            for _, key, _ in self.HEADERS:
                metric = values[channel.source].get(key); applicable = ((channel.signal == "CLK") or key not in {"frequency", "high", "low", "rise_slew", "fall_slew"})
                applicable &= not (channel.signal != "CS" and key in {"cs_setup", "cs_hold"})
                applicable &= not (channel.signal not in {"MOSI", "MISO", "IO0", "IO1", "IO2", "IO3"} and key in {"data_setup", "data_hold"})
                rule = rules[key]; ws.cell(row, current, f"{rule[1]:g}" if applicable else None)
                if metric and metric.value is not None and applicable:
                    measured = metric.value * scale.get(key, 1.0); ws.cell(row, current + 1, measured)
                    passed = measured <= rule[1] if rule[0] == "<=" else measured >= rule[1]
                    ws.cell(row, current + 1).font = ok_font if passed else bad_font; outcomes.append(passed)
                current += 2
            result = ws.cell(row, col); result.value = "Pass" if outcomes and all(outcomes) else ("Fail" if outcomes else "N/A")
            if outcomes: result.fill = ok_fill if all(outcomes) else bad_fill; result.font = ok_font if all(outcomes) else bad_font
        for cells in ws.iter_rows():
            for cell in cells: cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
        for row in range(3, 3 + len(channels)): ws.cell(row, 1).alignment = Alignment(horizontal="left", vertical="center")
        for cell in ws[1]: cell.fill, cell.font = title, Font(color="FFFFFF", bold=True)
        for cell in ws[2]: cell.fill, cell.font = header, Font(bold=True)
        ws.row_dimensions[1].height = 40; ws["A1"].comment = Comment(f"{protocol} Mode {mode} auto-detected from captured waveform.", f"{protocol} tool")
        for index in range(1, col + 1): ws.column_dimensions[get_column_letter(index)].width = 13
        ws.column_dimensions["A"].width = 26; ExcelReport.save_workbook(wb, destination)


class SPIMeasurementRunner:
    def __init__(self, scope: TekMSO64, output_dir: Path, status: Callable[[str], None], custom_specs: dict[str, dict[str, tuple[str, float]]]) -> None:
        self.scope, self.output_dir, self.status, self.custom_specs = scope, output_dir, status, custom_specs

    def run(self, channels: list[SPIChannelConfig]) -> Path:
        mapping = {channel.signal: channel for channel in channels}
        if not {"CLK", "CS", "MOSI"} <= set(mapping): raise ValueError("SPI requires CLK, CS, and MOSI channels.")
        self.output_dir.mkdir(parents=True, exist_ok=True); waveforms = {source: self.scope.read_waveform(source) for source in sorted({channel.source for channel in channels})}
        cleaners = {source: SignalCleaner(waveform, glitch_seconds=NO_GLITCH_FILTER_SECONDS) for source, waveform in waveforms.items()}
        decoder = SPIDecoder(cleaners[mapping["CLK"].source], cleaners[mapping["CS"].source], cleaners[mapping["MOSI"].source])
        mode, bounds, leading, trailing = decoder.decode(); self.status(f"SPI Mode {mode} detected (CPOL={mode // 2}, CPHA={mode % 2}).")
        values: dict[str, dict[str, Metric]] = {}
        sample_edges = leading if mode % 2 == 0 else trailing
        for channel in channels:
            direction = "Read" if channel.signal == "MISO" else "Write"
            metrics = TimingAnalyzer(cleaners[channel.source]).signal_metrics(
                voltage_thresholds=MeasurementRunner._timing_voltage_thresholds(
                    cleaners[channel.source], self.custom_specs.get(direction, {})))
            if channel.signal == "CLK":
                for key, edge_key in (("rise_slew", "rise"), ("fall_slew", "fall")):
                    edge = metrics[edge_key]; swing = cleaners[channel.source].v_high - cleaners[channel.source].v_low
                    metrics[key] = Metric(key.replace("_", " "), (.4 * swing / edge.value) if edge.value else None, "V/s", edge.cursor_start, edge.cursor_end)
            if channel.signal in {"MOSI", "MISO"}:
                edges = [edge for edge in cleaners[channel.source].edges() if bounds[0] < edge.time < bounds[1]]
                pairs = [(sample.time - edge.time, edge.time, sample.time) for sample in sample_edges for edge in edges if edge.time <= sample.time]
                holds = [(edge.time - sample.time, sample.time, edge.time) for sample in sample_edges for edge in edges if edge.time >= sample.time]
                for key, entries in (("data_setup", pairs), ("data_hold", holds)):
                    best = min(entries, default=None, key=lambda item: item[0]); metrics[key] = Metric(key.replace("_", " "), best[0] if best else None, "s", *(best[1:] if best else (None, None)))
            if channel.signal == "CS" and sample_edges:
                metrics["cs_setup"] = Metric("CS setup", sample_edges[0].time - bounds[0], "s", bounds[0], sample_edges[0].time)
                metrics["cs_hold"] = Metric("CS hold", bounds[1] - sample_edges[-1].time, "s", sample_edges[-1].time, bounds[1])
            values[channel.source] = metrics
        result_dir = self.output_dir / f"spi_mode_{mode}"; result_dir.mkdir(exist_ok=True); capture_dir = result_dir / "scope_captures"; capture_dir.mkdir(exist_ok=True); plots = result_dir / "plots"; plots.mkdir(exist_ok=True)
        if getattr(self.scope, "supports_hardcopy", True):
            self.status("Placing SPI cursors and saving scope captures…")
            for channel in channels:
                if not getattr(self.scope, "supports_hardcopy", False):
                    break
                for metric in values[channel.source].values():
                    if metric.cursor_start is None or metric.cursor_end is None:
                        continue
                    filename = capture_dir / f"{channel.signal}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', metric.name)}.png"
                    if not capture_scope_png(self.scope, metric.cursor_start, metric.cursor_end,
                                             metric.horizontal_level, filename, f"SPI {channel.signal} {metric.name}"):
                        self.status("Scope PNG capture unavailable; continuing with local plots.")
                        break
        WaveformPlotter.save_general(waveforms, plots / "general_spi.png", f"SPI Mode {mode} (CPOL={mode // 2}, CPHA={mode % 2}) — mapped channels")
        for channel in channels:
            for key, metric in values[channel.source].items():
                if key == "vdd" or metric.value is None: continue
                output = plots / f"{channel.signal}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', metric.name)}.png"
                WaveformPlotter.save(waveforms[channel.source], cleaners[channel.source], metric, output)
        report = result_dir / f"SPI_measurement_mode_{mode}.xlsx"; SPIReport().write(report, channels, mode, values, self.custom_specs); self.viewer_waveforms, self.viewer_values = waveforms, values; return report


class QSPIMeasurementRunner:
    """QSPI timing analysis for the CLK/CS pair and all enabled IO lanes."""

    DEFAULTS = {
        "Write": {"frequency": ("<=", 66.), "high": (">=", 7.), "low": (">=", 7.), "rise_ringback": (">=", 2.31),
                  "fall_ringback": ("<=", .8), "overshoot": ("<=", 3.6), "undershoot": (">=", -.5), "rise_slew": (">=", .1), "fall_slew": (">=", .1), "cs_setup": (">=", 5.), "cs_hold": (">=", 5.), "data_setup": (">=", 2.), "data_hold": (">=", 3.)},
        "Read": {"frequency": ("<=", 66.), "high": (">=", 7.), "low": (">=", 7.), "rise_ringback": (">=", 2.),
                 "fall_ringback": ("<=", .8), "overshoot": ("<=", 3.6), "undershoot": (">=", -.3), "rise_slew": (">=", .1), "fall_slew": (">=", .1), "cs_setup": (">=", 5.), "cs_hold": (">=", 5.), "data_setup": (">=", 2.), "data_hold": (">=", 3.)},
    }

    def __init__(self, scope: TekMSO64, output_dir: Path, status: Callable[[str], None], custom_specs: dict[str, dict[str, tuple[str, float]]]) -> None:
        self.scope, self.output_dir, self.status, self.custom_specs = scope, output_dir, status, custom_specs

    def run(self, channels: list[QSPIChannelConfig]) -> Path:
        mapping = {channel.signal: channel for channel in channels}; lanes = [channel for channel in channels if channel.signal.startswith("IO")]
        if not {"CLK", "CS", "IO0"} <= set(mapping): raise ValueError("QSPI requires CLK, active-low CS, and IO0.")
        self.output_dir.mkdir(parents=True, exist_ok=True); waveforms = {source: self.scope.read_waveform(source) for source in sorted({channel.source for channel in channels})}
        cleaners = {source: SignalCleaner(waveform, glitch_seconds=NO_GLITCH_FILTER_SECONDS) for source, waveform in waveforms.items()}
        mode, bounds, leading, trailing = SPIDecoder(cleaners[mapping["CLK"].source], cleaners[mapping["CS"].source], cleaners[mapping["IO0"].source]).decode()
        width = "Quad" if len(lanes) >= 4 else "Dual" if len(lanes) >= 2 else "Single"; self.status(f"QSPI {width} Mode {mode} detected (CPOL={mode // 2}, CPHA={mode % 2}).")
        sample_edges = leading if mode % 2 == 0 else trailing; values: dict[str, dict[str, Metric]] = {}
        for channel in channels:
            cleaner = cleaners[channel.source]
            metrics = TimingAnalyzer(cleaner).signal_metrics(
                voltage_thresholds=MeasurementRunner._timing_voltage_thresholds(
                    cleaner, self.custom_specs.get(channel.direction, {})))
            if channel.signal == "CLK":
                swing = cleaner.v_high - cleaner.v_low
                for key, timing in (("rise_slew", metrics["rise"]), ("fall_slew", metrics["fall"])): metrics[key] = Metric(key.replace("_", " "), .4 * swing / timing.value if timing.value else None, "V/s", timing.cursor_start, timing.cursor_end)
            if channel.signal.startswith("IO"):
                edges = [edge for edge in cleaner.edges() if bounds[0] < edge.time < bounds[1]]
                for key, entries in (("data_setup", [(sample.time - edge.time, edge.time, sample.time) for sample in sample_edges for edge in edges if edge.time <= sample.time]), ("data_hold", [(edge.time - sample.time, sample.time, edge.time) for sample in sample_edges for edge in edges if edge.time >= sample.time])):
                    best = min(entries, default=None, key=lambda item: item[0]); metrics[key] = Metric(key.replace("_", " "), best[0] if best else None, "s", *(best[1:] if best else (None, None)))
            if channel.signal == "CS" and sample_edges:
                metrics["cs_setup"] = Metric("CS setup", sample_edges[0].time - bounds[0], "s", bounds[0], sample_edges[0].time); metrics["cs_hold"] = Metric("CS hold", bounds[1] - sample_edges[-1].time, "s", sample_edges[-1].time, bounds[1])
            values[channel.source] = metrics
        result_dir = self.output_dir / f"qspi_{width.lower()}_mode_{mode}"; result_dir.mkdir(exist_ok=True); capture_dir = result_dir / "scope_captures"; capture_dir.mkdir(exist_ok=True); plots = result_dir / "plots"; plots.mkdir(exist_ok=True)
        if getattr(self.scope, "supports_hardcopy", True):
            self.status("Placing QSPI cursors and saving scope captures…")
            for channel in channels:
                if not getattr(self.scope, "supports_hardcopy", False):
                    break
                for metric in values[channel.source].values():
                    if metric.cursor_start is None or metric.cursor_end is None: continue
                    filename = capture_dir / f"{channel.signal}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', metric.name)}.png"
                    if not capture_scope_png(self.scope, metric.cursor_start, metric.cursor_end,
                                             metric.horizontal_level, filename, f"QSPI {channel.signal} {metric.name}"):
                        self.status("Scope PNG capture unavailable; continuing with local plots.")
                        break
        WaveformPlotter.save_general(waveforms, plots / "general_qspi.png", f"QSPI {width} Mode {mode} (CPOL={mode // 2}, CPHA={mode % 2}) — mapped channels")
        for channel in channels:
            for metric in values[channel.source].values():
                if metric.value is not None: WaveformPlotter.save(waveforms[channel.source], cleaners[channel.source], metric, plots / f"{channel.signal}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', metric.name)}.png")
        report = result_dir / f"QSPI_measurement_{width.lower()}_mode_{mode}.xlsx"; SPIReport().write(report, channels, mode, values, self.custom_specs, "QSPI", self.DEFAULTS); self.viewer_waveforms, self.viewer_values = waveforms, values; return report


class JTAGReport:
    HEADERS=(("Frequency\n(MHz)","frequency","≤"),("Overshoot\n(V)","overshoot","≤"),("Rising Ringback\n(V)","rise_ringback","≥"),("Undershoot\n(V)","undershoot","≥"),("Falling Ringback\n(V)","fall_ringback","≤"),("Setup Time\n(ns)","setup","≥"),("Hold Time\n(ns)","hold","≥"))
    def write(self,destination:Path,channels:list[JTAGChannelConfig],values:dict[str,dict[str,Metric]],custom:dict[str,dict[str,tuple[str,float]]])->None:
        wb=Workbook();ws=wb.active;ws.title="JTAG measurement";thin=Side(style="thin",color="808080");blue=PatternFill("solid",fgColor="1F4E78");head=PatternFill("solid",fgColor="D9EAF7");good,bad=Font(color="008000"),Font(color="C00000")
        for col,text in ((1,"Direction"),(2,"Signal Name"),(3,"Probe Location")): ws.merge_cells(start_row=1,start_column=col,end_row=2,end_column=col);ws.cell(1,col,text)
        col=4
        for text,_,op in self.HEADERS: ws.merge_cells(start_row=1,start_column=col,end_row=1,end_column=col+1);ws.cell(1,col,text);ws.cell(2,col,f"Spec ({op})");ws.cell(2,col+1,"Measure");col+=2
        ws.merge_cells(start_row=1,start_column=col,end_row=2,end_column=col);ws.cell(1,col,"Result")
        base={"frequency":("<=",100.),"overshoot":("<=",1.98),"rise_ringback":(">=",1.17),"undershoot":(">=",-.3),"fall_ringback":("<=",.63),"tdi_setup":(">=",3.),"tms_setup":(">=",5.),"hold":(">=",-15.)};scale={"frequency":1e-6,"tdi_setup":1e9,"tms_setup":1e9,"hold":1e9}
        for row,ch in enumerate(channels,3):
            ws.cell(row,1,ch.direction);ws.cell(row,2,ch.label);ws.cell(row,3,ch.location);rules=dict(base);rules.update(custom.get(ch.direction,{}));out=[];current=4
            for _,key,_ in self.HEADERS:
                metric_key=key if key!="setup" else ("tdi_setup" if ch.signal=="TDI" else "tms_setup")
                applicable=not(key=="frequency" and ch.signal!="TCK") and not(key=="setup" and ch.signal not in {"TDI","TMS"}) and not(key=="hold" and ch.signal not in {"TDI","TMS","TDO"})
                rule=rules.get(metric_key);metric=values[ch.source].get(metric_key);ws.cell(row,current,f"{rule[1]:g}" if applicable and rule else None)
                if applicable and metric and metric.value is not None and rule:
                    value=metric.value*scale.get(metric_key,1);ws.cell(row,current+1,value);passed=value<=rule[1] if rule[0]=="<=" else value>=rule[1];ws.cell(row,current+1).font=good if passed else bad;out.append(passed)
                current+=2
            ws.cell(row,col,"Pass" if out and all(out) else ("Fail" if out else "N/A"));ws.cell(row,col).font=good if out and all(out) else bad
        for cells in ws.iter_rows():
            for cell in cells:cell.alignment=Alignment(horizontal="center",vertical="center",wrap_text=True);cell.border=Border(left=thin,right=thin,top=thin,bottom=thin)
        for cell in ws[1]:cell.fill=blue;cell.font=Font(color="FFFFFF",bold=True)
        for cell in ws[2]:cell.fill=head;cell.font=Font(bold=True)
        for i in range(1,col+1):ws.column_dimensions[get_column_letter(i)].width=14
        ws.column_dimensions[2].width=28;ExcelReport.save_workbook(wb, destination)


class JTAGMeasurementRunner:
    def __init__(self,scope:TekMSO64,output:Path,status:Callable[[str],None],custom:dict[str,dict[str,tuple[str,float]]])->None:self.scope,self.output,self.status,self.custom=scope,output,status,custom
    def run(self,channels:list[JTAGChannelConfig])->Path:
        mapping={ch.signal:ch for ch in channels}
        if not {"TCK","TMS","TDI"}<=set(mapping):raise ValueError("JTAG requires TCK, TMS and TDI.")
        self.output.mkdir(parents=True,exist_ok=True);waves={s:self.scope.read_waveform(s) for s in sorted({channel.source for channel in channels})};clean={s:SignalCleaner(w,glitch_seconds=NO_GLITCH_FILTER_SECONDS) for s,w in waves.items()};tck=clean[mapping["TCK"].source];sample=[e for e in tck.edges() if e.direction=="rise"];values={}
        for ch in channels:
            metrics=TimingAnalyzer(clean[ch.source]).signal_metrics(
                voltage_thresholds=MeasurementRunner._timing_voltage_thresholds(
                    clean[ch.source], self.custom.get(ch.direction, {})))
            if ch.signal in {"TDI","TMS","TDO"}:
                edges=clean[ch.source].edges();pairs=[(s.time-e.time,e.time,s.time) for s in sample for e in edges if e.time<=s.time];holds=[(e.time-s.time,s.time,e.time) for s in sample for e in edges if e.time>=s.time]
                best=min(pairs,default=None,key=lambda x:x[0]);key="tdi_setup" if ch.signal=="TDI" else "tms_setup";metrics[key]=Metric(key,best[0] if best else None,"s",*(best[1:] if best else (None,None)));best=min(holds,default=None,key=lambda x:x[0]);metrics["hold"]=Metric("hold",best[0] if best else None,"s",*(best[1:] if best else (None,None)))
            values[ch.source]=metrics
        out=self.output/"jtag_results";out.mkdir(exist_ok=True);plots=out/"plots";plots.mkdir(exist_ok=True);WaveformPlotter.save_general(waves,plots/"general_jtag.png","JTAG — mapped channels")
        for ch in channels:
            for metric in values[ch.source].values():
                if metric.value is not None:WaveformPlotter.save(waves[ch.source],clean[ch.source],metric,plots/f"{ch.signal}_{re.sub(r'[^A-Za-z0-9_.-]+','_',metric.name)}.png")
        report=out/"JTAG_measurement.xlsx";JTAGReport().write(report,channels,values,self.custom);self.viewer_waveforms,self.viewer_values=waves,values;return report


class UARTReport:
    def write(self, destination: Path, channels: list[UARTChannelConfig], values: dict[str, dict[str, Metric]], custom: dict[str, dict[str, tuple[str, float]]]) -> None:
        wb=Workbook(); ws=wb.active; ws.title="UART measurement"; thin=Side(style="thin",color="808080"); blue=PatternFill("solid",fgColor="1F4E78"); head=PatternFill("solid",fgColor="D9EAF7")
        headers=("UART PORT","Voltage level","Net","Probe Point","VIHmax\n(V)","VIHmin\n(V)","VILmax\n(V)","VILmin\n(V)","Result")
        for col,text in enumerate(headers,1):ws.cell(1,col,text)
        for col,text in enumerate(("","","","","≤","≥","≤","≥",""),1):ws.cell(2,col,text)
        base={"overshoot":("<=",1.98),"rise_ringback":(">=",1.17),"fall_ringback":("<=",.63),"undershoot":(">=",-.3)}
        for row,ch in enumerate(channels,3):
            rules=dict(base);rules.update(custom.get(ch.direction,{}));ws.cell(row,1,ch.direction);ws.cell(row,2,ch.voltage_level);ws.cell(row,3,ch.label);ws.cell(row,4,ch.location);out=[]
            for col,key in enumerate(("overshoot","rise_ringback","fall_ringback","undershoot"),5):
                metric=values[ch.source].get(key);rule=rules[key]
                if metric and metric.value is not None:
                    ws.cell(row,col,metric.value);passed=metric.value<=rule[1] if rule[0]=="<=" else metric.value>=rule[1];ws.cell(row,col).font=Font(color="008000" if passed else "C00000");out.append(passed)
            ws.cell(row,9,"Pass" if out and all(out) else ("Fail" if out else "N/A"));ws.cell(row,9).fill=PatternFill("solid",fgColor="C6EFCE" if out and all(out) else "FFC7CE")
        for cells in ws.iter_rows():
            for cell in cells:cell.alignment=Alignment(horizontal="center",vertical="center",wrap_text=True);cell.border=Border(left=thin,right=thin,top=thin,bottom=thin)
        for cell in ws[1]:cell.fill=blue;cell.font=Font(color="FFFFFF",bold=True)
        for cell in ws[2]:cell.fill=head;cell.font=Font(bold=True)
        for col in range(1,10):ws.column_dimensions[get_column_letter(col)].width=18
        ws.column_dimensions[3].width=30;ExcelReport.save_workbook(wb, destination)


class VGAMeasurementRunner:
    def __init__(self,scope:TekMSO64,output:Path,status:Callable[[str],None],custom:dict[str,dict[str,tuple[str,float]]])->None:self.scope,self.output,self.status,self.custom=scope,output,status,custom
    def run(self,channels:list[VGAChannelConfig])->Path:
        self.output.mkdir(parents=True,exist_ok=True);waves={s:self.scope.read_waveform(s) for s in sorted({channel.source for channel in channels})};clean={s:SignalCleaner(w,glitch_seconds=NO_GLITCH_FILTER_SECONDS) for s,w in waves.items()};values={}
        for ch in channels:
            m=TimingAnalyzer(clean[ch.source]).signal_metrics();m["vhigh"]=Metric("Vhigh",clean[ch.source].v_high,"V");m["vlow"]=Metric("Vlow",clean[ch.source].v_low,"V");m["vmax"]=Metric("Vmax",float(np.max(waves[ch.source].volts)),"V");m["vmin"]=Metric("Vmin",float(np.min(waves[ch.source].volts)),"V");values[ch.source]=m
        rgb=[ch for ch in channels if ch.signal in {"R","G","B"}];rises={ch.source:next((e.time for e in clean[ch.source].edges() if e.direction=="rise"),None) for ch in rgb}
        for ch in rgb:
            if rises[ch.source] is not None:values[ch.source]["skew"]=Metric("RGB skew",max(abs(rises[ch.source]-other) for other in rises.values() if other is not None),"s")
        out=self.output/"vga_results";out.mkdir(exist_ok=True);plots=out/"plots";plots.mkdir(exist_ok=True);WaveformPlotter.save_general(waves,plots/"general_vga.png","VGA — mapped channels")
        for ch in channels:
            for metric in values[ch.source].values():
                if metric.value is not None:WaveformPlotter.save(waves[ch.source],clean[ch.source],metric,plots/f"{ch.signal}_{metric.name}.png")
        report=out/"VGA_measurement.xlsx";self._report(report,channels,values);self.viewer_waveforms,self.viewer_values=waves,values;return report
    def _report(self,path,channels,values):
        wb=Workbook();ws=wb.active;ws.title="VGA measurement";headers=("Net Name","Test Point","Vhigh","Vlow","Vmax","Vmin","Rise Time","Fall Time","Skew","Result")
        for col,text in enumerate(headers,1):ws.cell(1,col,text)
        base={"vhigh":(">=",.665),"vlow":(">=",0.),"vmax":("<=",.77),"vmin":(">=",0.),"rise":("<=",7.7e-9),"fall":("<=",7.7e-9),"skew":("<=",3.373e-9)}
        for row,ch in enumerate(channels,2):
            ws.cell(row,1,ch.label);ws.cell(row,2,ch.location);out=[]
            for col,key in enumerate(("vhigh","vlow","vmax","vmin","rise","fall","skew"),3):
                m=values[ch.source].get(key);rule=self.custom.get("RGB" if ch.signal in {"R","G","B"} else "Sync",{}).get(key,base[key])
                if m and m.value is not None:ws.cell(row,col,m.value*(1e9 if key in {"rise","fall","skew"} else 1));v=m.value;ok=v<=rule[1] if rule[0]=="<=" else v>=rule[1];out.append(ok)
            ws.cell(row,10,"Pass" if out and all(out) else "Fail")
        wb.save(path)


class SGPIOReport:
    """Write the SGPIO worksheet in the layout of SGPIO_measurement.xlsx."""

    HEADERS = (
        ("Vmax\n(V)", "vmax", "<="), ("Vmin\n(V)", "vmin", ">="),
        ("VIH_min\n(V)", "vih_min", ">="), ("VIL_max\n(V)", "vil_max", "<="),
        ("tR\n(ns)", "rise", "<="), ("tF\n(ns)", "fall", "<="),
        ("Frequency\n(MHz)", "frequency", "5 ~ 25"),
        ("Tsetup\n(ns)", "setup", ">="), ("Thold\n(ns)", "hold", ">="),
        ("Monotonic\nResult", "monotonic", "Pass"),
    )
    _SCALE = {"rise": 1e9, "fall": 1e9, "frequency": 1e-6,
              "setup": 1e9, "hold": 1e9}
    _DEFAULT = {
        "vmax": ("<=", 3.6), "vmin": (">=", -0.3),
        "vih_min": (">=", 2.0), "vil_max": ("<=", 0.8),
        "rise": ("<=", 6.0), "fall": ("<=", 6.0),
        "frequency_min": (">=", 5.0), "frequency_max": ("<=", 25.0),
        "setup": (">=", 0.0), "hold": (">=", 2.0),
    }

    @staticmethod
    def _pass(value: float, rule: tuple[str, float]) -> bool:
        return value <= rule[1] if rule[0] == "<=" else value >= rule[1]

    def write(self, destination: Path, channels: list[SGPIOChannelConfig],
              values: dict[str, dict[str, Metric]],
              custom: dict[str, dict[str, tuple[str, float]]]) -> None:
        workbook = Workbook(); sheet = workbook.active; sheet.title = "SGPIO measurement"
        thin = Side(style="thin", color="808080")
        blue = PatternFill("solid", fgColor="1F4E78")
        pale = PatternFill("solid", fgColor="D9EAF7")
        pass_fill = PatternFill("solid", fgColor="C6EFCE")
        fail_fill = PatternFill("solid", fgColor="FFC7CE")
        good = Font(color="008000"); bad = Font(color="C00000")
        static = (("Item", None), ("Signal Name", None), ("Probe Location", None))
        for column, (title, _) in enumerate(static, 1):
            sheet.merge_cells(start_row=1, start_column=column, end_row=2, end_column=column)
            sheet.cell(1, column, title)
        column = 4
        for title, _key, operator in self.HEADERS:
            sheet.merge_cells(start_row=1, start_column=column, end_row=1, end_column=column + 1)
            sheet.cell(1, column, title)
            sheet.cell(2, column, f"Spec ({operator})")
            sheet.cell(2, column + 1, "Measure")
            column += 2
        result_column = column
        sheet.merge_cells(start_row=1, start_column=result_column, end_row=2, end_column=result_column)
        sheet.cell(1, result_column, "Result")

        for row, channel in enumerate(channels, 3):
            role_rules = dict(self._DEFAULT); role_rules.update(custom.get(channel.driver, {}))
            sheet.cell(row, 1, channel.driver)
            sheet.cell(row, 2, channel.label)
            sheet.cell(row, 3, channel.location)
            decisions: list[bool] = []
            column = 4
            for _title, key, _operator in self.HEADERS:
                applicable = not (key == "frequency" and channel.signal != "SCLK")
                applicable = applicable and not (key in {"setup", "hold"} and channel.signal == "SCLK")
                metric = values.get(channel.label, {}).get(key)
                spec_cell, measured_cell = sheet.cell(row, column), sheet.cell(row, column + 1)
                if key == "frequency":
                    lower = role_rules["frequency_min"][1]
                    upper = role_rules["frequency_max"][1]
                    spec_cell.value = f"{lower:g} ~ {upper:g}"
                    if applicable and metric is not None and metric.value is not None:
                        displayed = metric.value * self._SCALE[key]
                        measured_cell.value = displayed
                        passed = self._pass(displayed, role_rules["frequency_min"]) and self._pass(displayed, role_rules["frequency_max"])
                        measured_cell.font = good if passed else bad; decisions.append(passed)
                elif key == "monotonic":
                    spec_cell.value = "Pass"
                    if applicable and metric is not None and metric.value is not None:
                        passed = bool(metric.value)
                        measured_cell.value = "Pass" if passed else "Fail"
                        measured_cell.font = good if passed else bad; decisions.append(passed)
                else:
                    rule = role_rules[key]
                    spec_cell.value = rule[1]
                    if applicable and metric is not None and metric.value is not None:
                        displayed = metric.value * self._SCALE.get(key, 1.0)
                        measured_cell.value = displayed
                        passed = self._pass(displayed, rule)
                        measured_cell.font = good if passed else bad; decisions.append(passed)
                column += 2
            outcome = "Pass" if decisions and all(decisions) else ("Fail" if decisions else "N/A")
            result = sheet.cell(row, result_column, outcome)
            if outcome == "Pass": result.fill = pass_fill; result.font = good
            elif outcome == "Fail": result.fill = fail_fill; result.font = bad

        for row in sheet.iter_rows():
            for cell in row:
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
        for cell in sheet[1]: cell.fill = blue; cell.font = Font(color="FFFFFF", bold=True)
        for cell in sheet[2]: cell.fill = pale; cell.font = Font(bold=True)
        for column_index in range(1, result_column + 1): sheet.column_dimensions[get_column_letter(column_index)].width = 14
        sheet.column_dimensions[get_column_letter(2)].width = 29; sheet.column_dimensions[get_column_letter(3)].width = 24
        # A diagonal cell means intentionally not measured, matching the
        # supplied measurement-report convention.  Clock rate is an SCLK
        # specification; setup/hold are data/control specifications.
        na_border = Border(left=thin, right=thin, top=thin, bottom=thin, diagonal=thin, diagonalUp=True)
        na_fill = PatternFill("solid", fgColor="BFBFBF")
        for row, channel in enumerate(channels, 3):
            columns = range(16, 18) if channel.signal != "SCLK" else range(18, 22)
            for column in columns:
                cell = sheet.cell(row, column); cell.value = None; cell.border = na_border
                if column % 2 == 0: cell.fill = na_fill
        sheet.freeze_panes = "D3"
        ExcelReport.save_workbook(workbook, destination)


class SGPIOMeasurementRunner:
    """Measure one captured SGPIO frame using the same raw/clean split as I2C."""

    def __init__(self, scope: TekMSO64, output: Path, status: Callable[[str], None],
                 custom: dict[str, dict[str, tuple[str, float]]]) -> None:
        self.scope, self.output, self.status, self.custom = scope, output, status, custom

    @staticmethod
    def _monotonic(cleaner: SignalCleaner) -> bool:
        """Reject a transition that reverses direction by more than 2 % swing.

        This operates only within the 30--70 % transition region, avoiding a
        legitimate overshoot/ringback on the stable high/low part of a pulse.
        """
        swing = max(cleaner.v_high - cleaner.v_low, 1e-12)
        tolerance = swing * 0.02
        time, volts = cleaner.waveform.time, cleaner.waveform.volts
        for edge in cleaner.edges():
            a = cleaner.edge_time(edge, .3); b = cleaner.edge_time(edge, .7)
            start, end = int(np.searchsorted(time, a)), int(np.searchsorted(time, b, side="right"))
            if end - start < 3: continue
            delta = np.diff(volts[start:end])
            if edge.direction == "rise" and np.any(delta < -tolerance): return False
            if edge.direction == "fall" and np.any(delta > tolerance): return False
        return True

    @staticmethod
    def _data_timing(clock: SignalCleaner, data: SignalCleaner) -> tuple[Metric, Metric]:
        sampling = [edge for edge in clock.edges() if edge.direction == "rise"]
        data_edges = data.edges()
        setup: list[tuple[float, float, float]] = []
        hold: list[tuple[float, float, float]] = []
        for sample in sampling:
            before = [edge for edge in data_edges if edge.time <= sample.time]
            after = [edge for edge in data_edges if edge.time >= sample.time]
            if before:
                edge = before[-1]; setup.append((sample.time - edge.time, edge.time, sample.time))
            if after:
                edge = after[0]; hold.append((edge.time - sample.time, sample.time, edge.time))
        pick_setup = min(setup, default=None, key=lambda item: item[0])
        pick_hold = min(hold, default=None, key=lambda item: item[0])
        return (Metric("Tsetup", pick_setup[0] if pick_setup else None, "s", *(pick_setup[1:] if pick_setup else (None, None))),
                Metric("Thold", pick_hold[0] if pick_hold else None, "s", *(pick_hold[1:] if pick_hold else (None, None))))

    def run(self, channels: list[SGPIOChannelConfig]) -> Path:
        mapping = {(channel.driver, channel.signal): channel for channel in channels}
        if len(mapping) != len(channels):
            raise ValueError("Each SGPIO signal type can be assigned only once per side.")
        sides = {channel.driver for channel in channels}
        missing_clocks = [side for side in sides if (side, "SCLK") not in mapping]
        if missing_clocks:
            raise ValueError("Each enabled SGPIO side needs its own SCLK channel: " + ", ".join(missing_clocks))
        self.status("Reading captured SGPIO waveforms...")
        self.output.mkdir(parents=True, exist_ok=True)
        waves = {source: self.scope.read_waveform(source) for source in sorted({channel.source for channel in channels})}
        cleaners = {source: SignalCleaner(wave, glitch_seconds=NO_GLITCH_FILTER_SECONDS) for source, wave in waves.items()}
        values: dict[str, dict[str, Metric]] = {}
        for channel in channels:
            cleaner = cleaners[channel.source]
            clock = cleaners[mapping[(channel.driver, "SCLK")].source]
            metrics = TimingAnalyzer(cleaner).signal_metrics()
            vmax, vmin = float(np.max(waves[channel.source].volts)), float(np.min(waves[channel.source].volts))
            metrics["vmax"] = Metric("Vmax", vmax, "V", horizontal_level=vmax)
            metrics["vmin"] = Metric("Vmin", vmin, "V", horizontal_level=vmin)
            metrics["vih_min"] = Metric("VIH min", cleaner.v_high, "V", horizontal_level=cleaner.v_high)
            metrics["vil_max"] = Metric("VIL max", cleaner.v_low, "V", horizontal_level=cleaner.v_low)
            metrics["monotonic"] = Metric("Monotonic", 1.0 if self._monotonic(cleaner) else 0.0, "")
            if channel.signal != "SCLK":
                metrics["frequency"] = Metric("Frequency", None, "Hz")
                metrics["setup"], metrics["hold"] = self._data_timing(clock, cleaner)
            else:
                metrics["setup"] = Metric("Tsetup", None, "s")
                metrics["hold"] = Metric("Thold", None, "s")
            values[channel.label] = metrics
        output = self.output / "sgpio_results"; output.mkdir(exist_ok=True)
        plots = output / "plots"; plots.mkdir(exist_ok=True)
        WaveformPlotter.save_general(waves, plots / "general_sgpio.png", "SGPIO - CH1 to CH4")
        self.status("Saving SGPIO cursor plots...")
        for channel in channels:
            for metric in values[channel.label].values():
                if metric.value is not None and metric.name != "Monotonic":
                    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", metric.name)
                    WaveformPlotter.save(waves[channel.source], cleaners[channel.source], metric,
                                         plots / f"{channel.driver}_{channel.signal}_{safe}.png")
        report = output / "SGPIO_measurement.xlsx"
        SGPIOReport().write(report, channels, values, self.custom)
        # The embedded viewer has one pane per physical scope source.  Retain
        # the first configured side for a reused source; the report itself
        # keeps separate metrics for all eight logical signal rows.
        viewer_values: dict[str, dict[str, Metric]] = {}
        for channel in channels:
            viewer_values.setdefault(channel.source, values[channel.label])
        self.viewer_waveforms, self.viewer_values = waves, viewer_values
        self.status(f"SGPIO report saved: {report}")
        return report


class PESTIReport:
    """PESTI workbook matching the supplied electrical/AC timing report."""
    HEADERS = (("Vmax", "vmax"), ("Vmin", "vmin"), ("VIH_min", "vih_min"), ("VIL_max", "vil_max"),
               ("tR (ns)", "rise"), ("tF (ns)", "fall"), ("tIIDLE", "iidle"), ("tTIDLE", "tidle"),
               ("tDPTAR", "dptar"), ("tAPTAR", "aptar"), ("tAPBI", "apbi"),
               ("tABREAK", "abreak"), ("tDBREAK", "dbreak"))
    DEFAULT = {"vmax": ("<=", 3.6), "vmin": (">=", -0.3), "vih_min": (">=", 2.0), "vil_max": ("<=", .8),
               "rise": ("<=", 120.), "fall": ("<=", 120.), "iidle": (">=", 0.), "tidle": ("<=", 1000.),
               "dptar": (">=", 100.), "aptar_min": (">=", .1), "aptar_max": ("<=", 200.), "apbi": (">=", 10.),
               "abreak_min": (">=", 50.), "abreak_max": ("<=", 55.), "dbreak": (">=", 50.)}
    SCALE = {"rise": 1e9, "fall": 1e9, "iidle": 1e9, "tidle": 1e9, "dptar": 1e9,
             "aptar": 1e6, "apbi": 1e6, "abreak": 1e6, "dbreak": 1e6}

    @staticmethod
    def _pass(value: float, rule: tuple[str, float]) -> bool:
        return value <= rule[1] if rule[0] == "<=" else value >= rule[1]

    def write(self, destination: Path, channels: list[PESTIChannelConfig], values: dict[str, dict[str, Metric]],
              custom: dict[str, dict[str, tuple[str, float]]]) -> None:
        wb = Workbook(); ws = wb.active; ws.title = "PESTI measurement"
        thin = Side(style="thin", color="808080"); blue = PatternFill("solid", fgColor="1F4E78"); pale = PatternFill("solid", fgColor="D9EAF7")
        good, bad = Font(color="008000"), Font(color="C00000"); pf, ff = PatternFill("solid", fgColor="C6EFCE"), PatternFill("solid", fgColor="FFC7CE")
        for col, title in enumerate(("Signal Name", "Probe Location") + tuple(title for title, _ in self.HEADERS) + ("Result",), 1): ws.cell(1, col, title)
        for col, (_title, key) in enumerate(self.HEADERS, 3):
            if key == "aptar": ws.cell(2, col, "0.1 ~ 200 us")
            elif key == "abreak": ws.cell(2, col, "50 ~ 55 us")
            else:
                rule = self.DEFAULT[key]; ws.cell(2, col, f"{rule[0]}{rule[1]:g}")
        ws.cell(2, 1, "Endpoint"); ws.cell(2, 2, "Custom values override these limits")
        for row, channel in enumerate(channels, 3):
            rules = dict(self.DEFAULT); rules.update(custom.get(channel.endpoint, {}))
            ws.cell(row, 1, channel.label); ws.cell(row, 2, channel.location); decisions = []
            for col, (_title, key) in enumerate(self.HEADERS, 3):
                metric = values.get(channel.source, {}).get(key)
                if metric is None or metric.value is None: continue
                displayed = metric.value * self.SCALE.get(key, 1.)
                ws.cell(row, col, displayed)
                if key == "aptar": passed = self._pass(displayed, rules["aptar_min"]) and self._pass(displayed, rules["aptar_max"])
                elif key == "abreak": passed = self._pass(displayed, rules["abreak_min"]) and self._pass(displayed, rules["abreak_max"])
                else: passed = self._pass(displayed, rules[key])
                ws.cell(row, col).font = good if passed else bad; decisions.append(passed)
            result = ws.cell(row, 16, "Pass" if decisions and all(decisions) else ("Fail" if decisions else "N/A"))
            if decisions: result.fill = pf if all(decisions) else ff; result.font = good if all(decisions) else bad
        for cells in ws.iter_rows():
            for cell in cells: cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
        for cell in ws[1]: cell.fill = blue; cell.font = Font(color="FFFFFF", bold=True)
        for cell in ws[2]: cell.fill = pale; cell.font = Font(bold=True)
        for col in range(1, 17): ws.column_dimensions[get_column_letter(col)].width = 15
        ws.column_dimensions[get_column_letter(1)].width = 27; ws.column_dimensions[get_column_letter(2)].width = 25; ws.freeze_panes = "C3"
        # Keep the template-like measurement sheet compact while preserving
        # endpoint-specific overrides (which cannot both fit in one Spec row).
        cs = wb.create_sheet("Custom specs"); cs.append(("Endpoint", "Parameter", "Operator", "Value", "Unit"))
        units = dict((key, unit) for key, _label, unit in PESTI_CUSTOM_SPEC_FIELDS)
        for endpoint in ("Initiator", "Target"):
            for key, (operator, value) in custom.get(endpoint, {}).items(): cs.append((endpoint, key, operator, value, units.get(key, "")))
        for cell in cs[1]: cell.fill = blue; cell.font = Font(color="FFFFFF", bold=True)
        for row in cs.iter_rows():
            for cell in row: cell.border = Border(left=thin, right=thin, top=thin, bottom=thin); cell.alignment = Alignment(horizontal="center", vertical="center")
        for col in range(1, 6): cs.column_dimensions[get_column_letter(col)].width = 20
        ExcelReport.save_workbook(wb, destination)


class PESTIMeasurementRunner:
    BAUD = 250_000.0
    BIT = 1 / BAUD

    def __init__(self, scope: TekMSO64, output: Path, status: Callable[[str], None], custom: dict[str, dict[str, tuple[str, float]]]) -> None:
        self.scope, self.output, self.status, self.custom = scope, output, status, custom

    def _frames(self, cleaner: SignalCleaner) -> list[tuple[float, float]]:
        """Find 8-data-bit + parity + stop UART frames on the PESTI wire."""
        x, state = cleaner.waveform.time, cleaner.state
        frames: list[tuple[float, float]] = []; next_allowed = x[0]
        for edge in cleaner.edges():
            if edge.direction != "fall" or edge.time < next_allowed: continue
            sample = min(state.size - 1, int(np.searchsorted(x, edge.time + .5 * self.BIT)))
            stop = min(state.size - 1, int(np.searchsorted(x, edge.time + 10.5 * self.BIT)))
            if not state[sample] and state[stop]:
                end = edge.time + 11 * self.BIT; frames.append((edge.time, end)); next_allowed = end - .1 * self.BIT
        return frames

    @staticmethod
    def _timed(name: str, entries: list[tuple[float, float, float]], unit: str = "s") -> Metric:
        if not entries: return Metric(name, None, unit)
        value, start, end = min(entries, key=lambda item: item[0]); return Metric(name, value, unit, start, end)

    def _break(self, cleaner: SignalCleaner) -> Metric:
        edges = cleaner.edges(); times = cleaner.waveform.time; lows: list[tuple[float, float, float]] = []
        for pos, edge in enumerate(edges):
            if edge.direction != "fall": continue
            release = next((candidate.time for candidate in edges[pos + 1:] if candidate.direction == "rise"), None)
            if release is not None and release - edge.time >= 40e-6: lows.append((release - edge.time, edge.time, release))
        return self._timed("BREAK", lows)

    def run(self, channels: list[PESTIChannelConfig]) -> Path:
        if not channels: raise ValueError("Enable at least one PESTI channel.")
        self.output.mkdir(parents=True, exist_ok=True); self.status("Reading captured PESTI waveforms...")
        waves = {source: self.scope.read_waveform(source) for source in sorted({channel.source for channel in channels})}
        clean = {source: SignalCleaner(wave, glitch_seconds=NO_GLITCH_FILTER_SECONDS) for source, wave in waves.items()}
        frame_map = {channel.source: self._frames(clean[channel.source]) for channel in channels}
        initiator = next((channel for channel in channels if channel.endpoint == "Initiator"), None)
        target = next((channel for channel in channels if channel.endpoint == "Target"), None)
        values: dict[str, dict[str, Metric]] = {}
        for channel in channels:
            analyzer = TimingAnalyzer(clean[channel.source]); metrics = analyzer.signal_metrics()
            vmax, vmin = float(np.max(waves[channel.source].volts)), float(np.min(waves[channel.source].volts))
            metrics.update({"vmax": Metric("Vmax", vmax, "V", horizontal_level=vmax), "vmin": Metric("Vmin", vmin, "V", horizontal_level=vmin),
                            "vih_min": Metric("VIH min", clean[channel.source].v_high, "V", horizontal_level=clean[channel.source].v_high), "vil_max": Metric("VIL max", clean[channel.source].v_low, "V", horizontal_level=clean[channel.source].v_low)})
            frames = frame_map[channel.source]; gaps = [(frames[i + 1][0] - frames[i][1], frames[i][1], frames[i + 1][0]) for i in range(len(frames) - 1)]
            metrics["iidle"] = self._timed("tIIDLE", gaps); metrics["tidle"] = self._timed("tTIDLE", gaps)
            break_metric = self._break(clean[channel.source]); metrics["abreak"] = Metric("tABREAK", break_metric.value, "s", break_metric.cursor_start, break_metric.cursor_end); metrics["dbreak"] = Metric("tDBREAK", break_metric.value, "s", break_metric.cursor_start, break_metric.cursor_end)
            values[channel.source] = metrics
        if initiator and target:
            init_frames, target_frames = frame_map[initiator.source], frame_map[target.source]
            turns_it = [(start - end, end, start) for _start, end in init_frames for start, _finish in target_frames if start >= end]
            turns_ti = [(start - end, end, start) for _start, end in target_frames for start, _finish in init_frames if start >= end]
            dptar = self._timed("tDPTAR", turns_it); aptar = self._timed("tAPTAR", turns_it); apbi = self._timed("tAPBI", turns_ti)
            for channel in channels:
                values[channel.source]["dptar"] = dptar; values[channel.source]["aptar"] = aptar; values[channel.source]["apbi"] = apbi
        else:
            for channel in channels:
                values[channel.source].update({key: Metric(key, None, "s") for key in ("dptar", "aptar", "apbi")})
        out = self.output / "pesti_results"; out.mkdir(exist_ok=True); plots = out / "plots"; plots.mkdir(exist_ok=True)
        WaveformPlotter.save_general(waves, plots / "general_pesti.png", "PESTI - CH1 to CH4")
        for channel in channels:
            for metric in values[channel.source].values():
                if metric.value is not None:
                    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", metric.name); WaveformPlotter.save(waves[channel.source], clean[channel.source], metric, plots / f"{channel.endpoint}_{safe}.png")
        report = out / "PESTI_measurement.xlsx"; PESTIReport().write(report, channels, values, self.custom)
        self.viewer_waveforms, self.viewer_values = waves, values; self.status(f"PESTI report saved: {report}"); return report


class UARTMeasurementRunner:
    def __init__(self,scope:TekMSO64,output:Path,status:Callable[[str],None],custom:dict[str,dict[str,tuple[str,float]]])->None:self.scope,self.output,self.status,self.custom=scope,output,status,custom
    def run(self,channels:list[UARTChannelConfig])->Path:
        self.output.mkdir(parents=True,exist_ok=True);waves={source:self.scope.read_waveform(source) for source in sorted({channel.source for channel in channels})};clean={source:SignalCleaner(wave,glitch_seconds=wave.dt*.25) for source,wave in waves.items()};values={ch.source:TimingAnalyzer(clean[ch.source]).signal_metrics(voltage_thresholds=MeasurementRunner._timing_voltage_thresholds(clean[ch.source],self.custom.get(ch.direction,{}))) for ch in channels};out=self.output/"uart_results";out.mkdir(exist_ok=True);plots=out/"plots";plots.mkdir(exist_ok=True);WaveformPlotter.save_general(waves,plots/"general_uart.png","UART — mapped channels")
        for ch in channels:
            for metric in values[ch.source].values():
                if metric.value is not None:WaveformPlotter.save(waves[ch.source],clean[ch.source],metric,plots/f"{ch.direction}_{metric.name}.png")
        report=out/"UART_measurement.xlsx";UARTReport().write(report,channels,values,self.custom);self.viewer_waveforms,self.viewer_values=waves,values;return report
