"""Offline regression cases for the I2C review fixes."""

import json
import shutil
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
from matplotlib.figure import Figure
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "review"))

from hw_validation.analysis.i2c_results import I2CProfile, I2CResult, I2CTest, _assess_timing_margin, analyze, evaluate
from hw_validation.analysis.i2c_timing import SignalCleaner
from hw_validation.analysis.i2c_uncertainty import TimingUncertainty
from hw_validation.core.models import ChannelConfig, Metric, Waveform
from hw_validation.instruments.tek_mso64 import I2CReplaySource, LocalWaveformSource, TekMSO64
from hw_validation.gui.waveform_viewer import WaveformViewer
from hw_validation.run.protocols import ExcelReport, MeasurementRunner


HANDOFF = ROOT / "specs/001-hardware-validation/contracts/i2c-handoff.json"
FIXTURES = ROOT / "tests/fixtures/tektronix_dat"
PROBES = [
    ChannelConfig(True, "SCL", "CH1", "SCL", "Master", "Clock"),
    ChannelConfig(True, "SDA", "CH2", "SDA", "Master", "Data"),
]


class I2CReviewTest(unittest.TestCase):
    def setUp(self):
        self.profile = I2CProfile.from_dict(json.loads(HANDOFF.read_text(encoding="utf-8"))["profile"])

    @staticmethod
    def timing_uncertainty():
        channel = dict(input_noise_rms_v=0.000994, bandwidth_hz=250e6, volts_per_div=0.05)
        return dict(model="MSO64B", channels={"CH1": channel, "CH2": channel})

    def test_missing_result_and_exact_limits(self):
        test = self.profile.tests[0]
        self.assertEqual(evaluate(test, Metric("Setup", None, "s"))[1], "INCONCLUSIVE")
        source = LocalWaveformSource(FIXTURES / "04_i2c_setup_at_limit")
        waves = {probe.source: source.read_waveform(probe.source) for probe in PROBES}
        self.assertEqual(analyze(PROBES, waves, profile=self.profile).verdict, "PASS")
        strict = replace(self.profile, tests=(replace(test, limits=((">", 100),)),))
        self.assertEqual(analyze(PROBES, waves, profile=strict).verdict, "FAIL")

    def test_worst_value_for_both_limits(self):
        test = I2CTest("setup", "data_setup", "ns", ((">=", 90), ("<=", 110)))
        for values, expected, verdict in (((87, 115), 115, "FAIL"), ((97, 109), 109, "PASS")):
            candidates = tuple(Metric("Setup", value / 1e9, "s", index, index + 1)
                               for index, value in enumerate(values))
            result, actual, _ = evaluate(test, Metric("Setup", None, "s", candidates=candidates))
            self.assertAlmostEqual(result.value * 1e9, expected)
            self.assertEqual(actual, verdict)
            self.assertEqual(result.cursor_start, 1)

    def test_timing_uncertainty_uses_the_slope_of_each_crossing(self):
        uncertainty = TimingUncertainty.from_dict(self.timing_uncertainty())
        first = Waveform(np.array([-1, 1]) * 1e-9, np.array([0.995, 1.005]), "CH2")
        second = Waveform(np.array([99, 101]) * 1e-9, np.array([0.998, 1.002]), "CH1")
        metric = Metric("Setup", 100e-9, "s", 0., 100e-9, 1., 1.)
        self.assertAlmostEqual(uncertainty.estimate(metric, first, second) * 1e9, 0.54360346)

    def test_timing_warning_uses_the_event_with_least_adjusted_margin(self):
        configuration = self.timing_uncertainty()
        configuration.update(warning_factor=2., residual_skew_s=0.1e-9)
        uncertainty = TimingUncertainty.from_dict(configuration)
        test = replace(self.profile.tests[0], limits=((">=", 100), ("<=", 106)))
        nominal = Metric("Setup", 101e-9, "s", 0.5e-9, 101.5e-9, 1., 1.)
        shallow = Metric("Setup", 104e-9, "s", 200.5e-9, 304.5e-9, 1., 1.)
        metric = Metric("Setup", None, "s", candidates=(nominal, shallow))
        first = Waveform(np.array([0, 1, 200, 201]) * 1e-9, np.array([0., 2., 0.9999, 1.0001]), "CH2")
        second = Waveform(np.array([101, 102, 304, 305]) * 1e-9, np.array([0., 2., 0., 2.]), "CH1")
        representative, verdict, reason = evaluate(test, metric)
        result = I2CResult(test, "CH2", representative, verdict, reason, {}, "CH1")
        result = _assess_timing_margin(result, metric, {"CH1": second, "CH2": first}, uncertainty)
        self.assertIs(result.metric, nominal)
        self.assertEqual(result.verdict, "PASS")
        self.assertTrue(result.near_limit)
        self.assertAlmostEqual(result.timing_margin.measured, 104)
        self.assertAlmostEqual(result.timing_margin.nominal, 2)
        self.assertAlmostEqual(result.timing_margin.allowance, 2 * result.timing_margin.dta_rms + 0.1)

    def test_timing_warning_keeps_board_verdict_and_reaches_report(self):
        document = json.loads(HANDOFF.read_text(encoding="utf-8"))["profile"]
        document["timing_uncertainty"] = self.timing_uncertainty()
        profile = I2CProfile.from_dict(document)
        source = LocalWaveformSource(FIXTURES / "04_i2c_setup_at_limit")
        waves = {probe.source: source.read_waveform(probe.source) for probe in PROBES}
        for limits, verdict, near_limit in (
            (((">=", 100),), "PASS", True),
            ((("<=", 120),), "PASS", True),
            (((">=", 99), ("<=", 121)), "PASS", False),
            (((">", 100),), "FAIL", False),
        ):
            with self.subTest(limits=limits):
                selected = replace(profile, tests=(replace(profile.tests[0], limits=limits),))
                result, = analyze(PROBES, waves, profile=selected).results
                self.assertEqual(result.verdict, verdict)
                self.assertEqual(result.near_limit, near_limit)
        incomplete = replace(profile, timing_uncertainty=replace(
            profile.timing_uncertainty, channels={"CH2": profile.timing_uncertainty.channels["CH2"]}))
        result, = analyze(PROBES, waves, profile=incomplete).results
        self.assertEqual(result.verdict, "PASS")
        self.assertIsNone(result.timing_margin)
        self.assertIn("CH1", result.timing_margin_note)

        with tempfile.TemporaryDirectory() as output:
            runner = MeasurementRunner(source, Path(output), lambda _: None, save_manifest=True)
            report = runner.run(PROBES, profile=profile)
            data = json.loads(report.with_name("manifest.json").read_text(encoding="utf-8"))
            self.assertEqual((data["verdict"], data["near_limit_count"]), ("PASS", 1))
            result, = data["results"]
            with report.open("rb") as stream:
                workbook = load_workbook(stream)
                try:
                    headers, values = list(workbook["I2C measurement"].values)
                    row = dict(zip(headers, values))
                    self.assertEqual((row["Verdict"], row["Warning"]), ("PASS", "Near limit"))
                    self.assertAlmostEqual(row["DTA RMS"], result["timing_margin"]["dta_rms"])
                    self.assertLess(row["Adjusted margin"], 0)
                finally:
                    workbook.close()

    def test_auto_timing_uses_scope_settings_and_replays_from_excel(self):
        profile = replace(self.profile, timing_uncertainty=TimingUncertainty.from_dict({"mode": "auto"}))
        source = LocalWaveformSource(FIXTURES / "04_i2c_setup_at_limit")
        scope = TekMSO64("127.0.0.1")
        scope.identity = "TEKTRONIX,MSO66B,fixture,0"
        response = {"ACQuire:MODe?": "SAMPLE", "HORizontal:MODE:SAMPLERate?": "2.5e10"}
        for name, scale in (("CH1", ".5"), ("CH2", ".6")):
            values = {"SCAle": scale, "BANdwidth": "250e6", "TERmination": "1e6",
                      "PROBe:GAIN": ".1", "PROBe:UNIts": '"V"', "PROBEFunc:EXTAtten": "1",
                      "PROBEFunc:EXTUnits:STATE": "0"}
            response.update({f"{name}:{command}?": value for command, value in values.items()})
        scope.scope = MagicMock()
        scope.scope.query.side_effect = response.__getitem__
        with tempfile.TemporaryDirectory() as output, patch.multiple(
            scope, wait_for_capture=MagicMock(return_value="capture-1"),
            verify_saved_capture=MagicMock(), read_waveform=source.read_waveform,
            _scope_channel_clipping=MagicMock(return_value=False),
        ):
            runner = MeasurementRunner(scope, Path(output), lambda _: None)
            report = runner.run(PROBES, profile=profile)
            result, = runner.viewer_analysis.results
            self.assertTrue(result.near_limit)
            self.assertEqual(scope.verify_saved_capture.call_args.args, ("capture-1",))
            settings = runner.last_run[1]["timing_uncertainty"]
            self.assertEqual((settings["model"], settings["mode"]), ("MSO66B", "auto"))
            self.assertAlmostEqual(settings["channels"]["CH1"]["input_noise_rms_v"], 0.000994)
            self.assertAlmostEqual(settings["channels"]["CH1"]["probe_attenuation"], 10.)
            self.assertAlmostEqual(settings["channels"]["CH2"]["input_noise_rms_v"], 0.00199)
            self.assertIn("adjacent", settings["channels"]["CH2"]["noise_source"])
            replay = MeasurementRunner(LocalWaveformSource(report.parent), Path(output), lambda _: None)
            replay.run(PROBES, profile=profile)
            replay_result, = replay.viewer_analysis.results
            self.assertEqual(replay_result.timing_margin, result.timing_margin)

            manual = TimingUncertainty.from_dict(self.timing_uncertainty())
            scope.scope.query.reset_mock()
            runner = MeasurementRunner(scope, Path(output), lambda _: None, timing_uncertainty=manual)
            runner.run(PROBES, profile=profile)
            scope.scope.query.assert_not_called()
            self.assertEqual(runner.last_run[1]["timing_uncertainty"]["mode"], "manual")

    def test_auto_timing_reports_missing_or_unsupported_capture_settings(self):
        auto = TimingUncertainty.from_dict({"mode": "auto", "warning_factor": 2})
        unsupported = auto.resolve_auto({"model": "MSO64B", "sample_rate_hz": "6.25e9",
                                         "acquisition_mode": "SAMPLE"}, ["CH1", "CH2"])
        self.assertIn("12.5 or 25 GS/s", unsupported.note)
        source = LocalWaveformSource(FIXTURES / "04_i2c_setup_at_limit")
        waves = {probe.source: source.read_waveform(probe.source) for probe in PROBES}
        result, = analyze(PROBES, waves, profile=self.profile, timing_uncertainty=unsupported).results
        self.assertEqual(result.verdict, "PASS")
        self.assertIsNone(result.timing_margin)
        self.assertIn("DTA unavailable", result.timing_margin_note)
        self.assertIn("No scope settings", auto.resolve_auto({}, ["CH1"]).note)
        self.assertEqual(unsupported.warning_factor, 2)

    def test_handoff_replay_persists_report_images_and_capture_links(self):
        source = I2CReplaySource(HANDOFF)
        with tempfile.TemporaryDirectory() as output:
            runner = MeasurementRunner(source, Path(output), lambda _: None, save_manifest=True)
            first = runner.run(PROBES)
            second = runner.run(PROBES)
            self.assertNotEqual(first.parent, second.parent)
            for report in (first, second):
                data = json.loads(report.with_name("manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(data["capture_id"], "cap-1")
                self.assertEqual(data["origin_run_id"], "run-1")
                row, = data["results"]
                self.assertEqual(row["verdict"], "FAIL")
                self.assertAlmostEqual(row["metric"]["cursor_start"] * 1e9, 410)
                self.assertAlmostEqual(row["metric"]["cursor_end"] * 1e9, 490)
                self.assertTrue((report.parent / row["image"]).is_file())
                waveform = data["channels"]["CH2"]["volts"]
                self.assertTrue((report.parent / waveform["file"]).is_file())
                self.assertEqual(len(waveform["sha256"]), 64)
                workbook = load_workbook(report)
                try:
                    sheet = workbook["I2C measurement"]
                    self.assertAlmostEqual(sheet["D2"].value, 80)
                    self.assertEqual(sheet["G2"].value, "FAIL")
                    self.assertEqual(sheet["O2"].hyperlink.target, row["image"])
                    self.assertEqual(workbook["Decode"]["C3"].value, "ADDRESS Incomplete")
                finally:
                    workbook.close()

    def test_default_run_can_be_reviewed_and_replayed_without_manifest(self):
        source = I2CReplaySource(HANDOFF)
        with tempfile.TemporaryDirectory() as output:
            board = Path(output) / "Board-A_RevB_SN042"
            runner = MeasurementRunner(source, board, lambda _: None)
            report = runner.run(PROBES, transcript=[{"kind": "command_sent", "text": "fixture"}])
            run = report.parent
            self.assertEqual(run.parent, board)
            self.assertFalse((run / "manifest.json").exists())
            self.assertTrue((run / "waveforms").is_dir())
            self.assertTrue((run / "images").is_dir())
            relocated = Path(output) / "reviewer" / run.name
            shutil.copytree(run, relocated)
            run = relocated
            report = run / report.name
            replay = LocalWaveformSource(run)
            self.assertEqual(replay.available_channels(), ["CH1", "CH2"])
            np.testing.assert_array_equal(replay.read_waveform("CH2").volts,
                                          source.read_waveform("CH2").volts)
            workbook = load_workbook(report)
            try:
                summary = dict(workbook["Run"].values)
                self.assertEqual(summary["capture_id"], "cap-1")
                self.assertEqual(summary["verdict"], "FAIL")
                results = workbook["I2C measurement"]
                self.assertNotIn("Manifest", next(results.values))
                self.assertTrue((run / results["O2"].hyperlink.target).is_file())
                self.assertTrue((run / workbook["Waveforms"]["B2"].hyperlink.target).is_file())
                self.assertIsNotNone(workbook["Waveforms"]["E2"].value)
                setup = {(section, field): value for section, field, value in workbook["Setup"].values}
                self.assertEqual(setup["profile", "tests[1].limits[1][2]"], 100)
                self.assertEqual(workbook["Transcript"]["B2"].value, "fixture")
            finally:
                workbook.close()

    def test_repeated_start_resets_address_and_ack_grouping(self):
        source = LocalWaveformSource(FIXTURES / "02_i2c_restart_nack")
        waves = {ch: source.read_waveform(ch) for ch in source.available_channels()}
        results = analyze(PROBES, waves, profile=self.profile)
        self.assertEqual([event.label for event in results.events],
                         ["START", "ADDR 0x50 Write", "ACK", "0x10", "ACK", "R.START",
                          "ADDR 0x50 Read", "ACK", "0x3C", "NACK", "STOP"])
        figure = Figure()
        waveform_axis, decode_axis = figure.subplots(2)
        viewer = SimpleNamespace(protocol="I2C", i2c_analysis=results,
                                 _decode_artists={}, _selected_decode=None)
        WaveformViewer._draw_decode(viewer, [waveform_axis], results.cleaners, decode_axis)
        labels = {artist.get_text(): (artist, event) for artist, event in viewer._decode_artists.items()}
        artist, data = labels["0x3C"]
        self.assertEqual(artist.xy[0], (data.start + data.end) * .5e9)
        viewer._full_xlim = (0, 95_000)
        viewer._set_table_selection_visual = MagicMock()
        viewer.refresh = MagicMock()
        WaveformViewer._select_decode_event(viewer, SimpleNamespace(artist=artist))
        self.assertIs(viewer._selected_decode, data)
        self.assertLess(viewer._zoom_xlim[0], data.start * 1e9)
        self.assertGreater(viewer._zoom_xlim[1], data.end * 1e9)

    def test_viewer_uses_evaluated_result_instead_of_comparing_again(self):
        uncertainty = TimingUncertainty.from_dict(self.timing_uncertainty())
        for source, profile, measured, verdict in (
            (I2CReplaySource(HANDOFF), self.profile, "80 ns", "FAIL"),
            (LocalWaveformSource(FIXTURES / "04_i2c_setup_at_limit"),
             replace(self.profile, timing_uncertainty=uncertainty), "100 ns", "PASS • Warning"),
        ):
            waves = {probe.source: source.read_waveform(probe.source) for probe in PROBES}
            analysis = analyze(PROBES, waves, profile=profile)
            result, = analysis.results
            viewer = SimpleNamespace(_selected_measurement=None, _table_entries={}, _table_row_cells={},
                                     _table_row_order=[], result_table_body=MagicMock(), i2c_analysis=analysis,
                                     _i2c_items={(result.channel, result.test.test_id): result}, mapping={"CH2": "SDA"},
                                     _table_columns=(("", 1, "w"),) * 6,
                                     _scroll_result_table=MagicMock(), _update_result_table_scroll=MagicMock())
            with patch("hw_validation.gui.waveform_viewer.tk.Label") as label:
                WaveformViewer._populate_results_table(viewer, ["CH2"])
            texts = [call.kwargs["text"] for call in label.call_args_list]
            self.assertIn(measured, texts)
            self.assertIn(verdict, texts)
            if result.near_limit:
                self.assertTrue(any("Near limit\nAdjusted margin" in message for message in texts))

    def test_profile_thresholds_are_used_for_each_marker(self):
        source = I2CReplaySource(HANDOFF)
        waves = {probe.source: source.read_waveform(probe.source) for probe in PROBES}
        adjusted = replace(self.profile.tests[0], timing_crossing_v=(("SCL", 1.2), ("SDA", .9)))
        analysis = analyze(PROBES, waves, profile=replace(self.profile, tests=(adjusted,)))
        result, = analysis.results
        self.assertEqual(result.marker_channels, ("CH2", "CH1"))
        self.assertEqual((result.metric.horizontal_level, result.metric.reference_level), (.9, 1.2))
        self.assertNotAlmostEqual(result.metric.value * 1e9, 80)

    def test_missing_sda_does_not_turn_into_a_pass(self):
        with tempfile.TemporaryDirectory() as output:
            source = LocalWaveformSource(FIXTURES / "05_i2c_missing_sda")
            runner = MeasurementRunner(source, Path(output), lambda _: None)
            report = runner.run(PROBES, profile=self.profile)
            result, = runner.viewer_analysis.results
            self.assertEqual(result.verdict, "INCONCLUSIVE")
            self.assertIn("CH2", result.reason)
            self.assertTrue(report.is_file())

    def test_histogram_distinguishes_a_short_plateau_from_isolated_samples(self):
        volts = np.r_[np.zeros(50_000), np.full(24, 3.25), np.zeros(50_000), np.full(24, 3.25), [3.8, 3.8]]
        times = np.arange(volts.size) * .1e-9
        self.assertEqual(SignalCleaner._histogram_rail_levels(volts, times), (0., 3.25))
        scattered = np.zeros(volts.size)
        scattered[np.arange(48) * 2000] = 3.25
        scattered[-2:] = 3.8
        with self.assertRaisesRegex(ValueError, "plateau"):
            SignalCleaner._histogram_rail_levels(scattered, times)

    def test_local_source_validates_ascii_and_loads_only_numeric_npy(self):
        for case, message in (("09_truncated_data", "25"), ("10_nonfinite_sample", "non-finite"),
                              ("11_missing_header", "missing")):
            with self.subTest(case=case), self.assertRaisesRegex((ValueError, FileNotFoundError), message):
                LocalWaveformSource(FIXTURES / case).read_waveform("CH2")
        self.assertEqual(LocalWaveformSource(FIXTURES / "08_eight_channels").available_channels()[-1], "CH8")
        with tempfile.TemporaryDirectory() as output:
            path = Path(output)
            np.save(path / "ch1_time.npy", np.arange(3.), allow_pickle=False)
            np.save(path / "ch1_volts.npy", np.arange(3.), allow_pickle=False)
            source = LocalWaveformSource(path)
            np.testing.assert_array_equal(source.read_waveform("CH1").volts, np.arange(3.))
            (path / "ch1_volts.npy").write_bytes(b"invalid array")
            with self.assertRaises(ValueError):
                source.read_waveform("CH1")

    def test_locked_export_keeps_saved_run_available_for_retry(self):
        with tempfile.TemporaryDirectory() as output:
            runner = MeasurementRunner(I2CReplaySource(HANDOFF), Path(output), lambda _: None)
            with patch.object(ExcelReport, "save_workbook", side_effect=PermissionError("locked")):
                with self.assertRaisesRegex(OSError, "Run evidence is saved"):
                    runner.run(PROBES)
            report = runner.last_run[2]
            self.assertFalse(report.with_name("manifest.json").exists())
            self.assertTrue((report.parent / "waveforms/ch1_time.npy").is_file())
            runner.export_report(report)
            self.assertTrue(report.is_file())
            other_destination = Path(output) / "exported.xlsx"
            runner.export_report(other_destination)
            workbook = load_workbook(other_destination)
            try:
                link = workbook["I2C measurement"]["O2"].hyperlink.target
                self.assertTrue((other_destination.parent / link).is_file())
            finally:
                workbook.close()


class I2CMeasurementRegressionTest(unittest.TestCase):
    def setUp(self):
        document = json.loads(HANDOFF.read_text(encoding="utf-8"))
        self.profile = I2CProfile.from_dict(document["profile"])
        self.setup = self.profile.tests[0]

    @staticmethod
    def fixture(name, channels=("CH1", "CH2")):
        source = LocalWaveformSource(FIXTURES / name)
        return {channel: source.read_waveform(channel) for channel in channels}

    def measure(self, waves, test, probes=PROBES):
        result, = analyze(probes, waves, profile=replace(self.profile, tests=(test,))).results
        return result

    def test_profile_loads_stimulus_and_electrical_options(self):
        profile = json.loads(HANDOFF.read_text(encoding="utf-8"))["profile"]
        profile["tests"][0]["stimulus_bits"] = [{"clock": 2, "value": 0}]
        profile["tests"].append({"test_id": "peak", "method": "i2c.undershoot", "unit": "V",
                                 "window_s": [27e-9, 39e-9], "amplitude_mode": "relative",
                                 "reference_v": 0, "clip_low_v": -.5})
        profile["tests"].append({"test_id": "dip", "method": "i2c.high_excursion_depth", "unit": "V",
                                 "window_s": [17e-9, 23e-9], "threshold_v": 2.31})
        setup, peak, dip = I2CProfile.from_dict(profile).tests
        self.assertEqual(setup.stimulus_bits, ((2, 0),))
        self.assertEqual((peak.window_s, peak.reference_v, peak.clip_low_v), ((27e-9, 39e-9), 0., -.5))
        self.assertEqual(dip.threshold_v, 2.31)

    def test_missing_samples_cannot_move_setup_marker(self):
        original = self.fixture("03_i2c_partial_80ns")
        self.assertEqual(self.measure(original, self.setup).verdict, "FAIL")
        with tempfile.TemporaryDirectory() as output:
            root = Path(output)
            for channel, waveform in original.items():
                indices = np.delete(np.arange(waveform.time.size), [18, 19, 20]) if channel == "CH2" else slice(None)
                np.save(root / f"{channel.lower()}_time.npy", waveform.time[indices], allow_pickle=False)
                np.save(root / f"{channel.lower()}_volts.npy", waveform.volts[indices], allow_pickle=False)
            runner = MeasurementRunner(LocalWaveformSource(root), root / "results", lambda _: None)
            runner.run(PROBES, profile=self.profile)
            result, = runner.viewer_analysis.results
            self.assertEqual(result.verdict, "INCONCLUSIVE")
            self.assertIn("gap", result.reason)
        mixed = self.fixture("07_mixed_timebase", ("CH1", "CH4"))
        self.assertNotEqual(mixed["CH1"].dt, mixed["CH4"].dt)

    def test_stimulus_setup_keeps_negative_candidate(self):
        axis = np.arange(1000) * 1e-9
        scl = np.where(((axis >= 150e-9) & (axis < 400e-9))
                       | ((axis >= 520e-9) & (axis < 780e-9)) | (axis >= 900e-9), 0., 3.)
        sda = np.where(((axis >= 100e-9) & (axis < 280e-9)) | (axis >= 784e-9), 0., 3.)
        waves = {"CH1": Waveform(axis, scl, "CH1"), "CH2": Waveform(axis, sda, "CH2")}
        self.assertEqual(self.measure(waves, self.setup).verdict, "INCONCLUSIVE")
        test = replace(self.setup, stimulus_bits=((1, 1), (2, 0)))
        result = self.measure(waves, test)
        self.assertAlmostEqual(result.metric.value * 1e9, -4.)
        self.assertEqual(result.verdict, "FAIL")

    def test_voltage_uses_weak_high_window_and_stores_markers(self):
        axis = np.arange(300) * 1e-9
        volts = np.r_[np.zeros(30), np.full(100, 3.3), np.zeros(30), np.full(60, 1.8), np.zeros(80)]
        waves = {"CH2": Waveform(axis, volts, "CH2")}
        test = I2CTest("vh", "high_voltage", "V", ((">=", 2.),), "fixture", ("SDA",))
        self.assertEqual(self.measure(waves, test, PROBES[1:]).verdict, "INCONCLUSIVE")
        result = self.measure(waves, replace(test, window_s=(180e-9, 210e-9)), PROBES[1:])
        self.assertEqual((result.verdict, result.metric.value), ("FAIL", 1.8))
        self.assertEqual((result.metric.cursor_start, result.metric.cursor_end), (180e-9, 210e-9))

    def test_threshold_verdict_does_not_change_with_time_origin(self):
        waves = self.fixture("04_i2c_setup_at_limit")
        for offset in (0., 1e-6, .01, -.01):
            shifted = {channel: replace(wave, time=wave.time + offset) for channel, wave in waves.items()}
            for op, verdict in ((">=", "PASS"), (">", "FAIL")):
                with self.subTest(offset=offset, operator=op):
                    self.assertEqual(self.measure(shifted, replace(self.setup, limits=((op, 100),))).verdict, verdict)
        for offset, verdict in ((-.25e-9, "PASS"), (.25e-9, "FAIL")):
            shifted = {**waves, "CH2": replace(waves["CH2"], time=waves["CH2"].time + offset)}
            self.assertEqual(self.measure(shifted, self.setup).verdict, verdict)
        frequency = I2CTest("freq", "frequency", "kHz", (("<=", 400),), "fixture", ("SCL",))
        self.assertEqual(self.measure(self.fixture("01_i2c_ack"), frequency).verdict, "PASS")

    def test_start_setup_never_measures_between_transactions(self):
        original = self.fixture("01_i2c_ack")
        repeated = {}
        for channel, wave in original.items():
            volts = np.r_[wave.volts, np.full(200, 3.), wave.volts]
            repeated[channel] = Waveform(wave.time[0] + np.arange(volts.size) * wave.dt, volts, channel)
        test = replace(self.setup, method="start_setup")
        self.assertEqual(self.measure(repeated, test).verdict, "INCONCLUSIVE")
        self.assertIsNotNone(self.measure(self.fixture("02_i2c_restart_nack"), test).metric.value)

    def test_pulse_width_accepts_one_crossing_level(self):
        test = I2CTest("width", "high", "ns", ((">=", 100),), "fixture", ("SCL",), (("SCL", 1.5),))
        waves = self.fixture("01_i2c_ack")
        result = self.measure(waves, test)
        self.assertEqual(result.verdict, "PASS")
        self.assertEqual((result.metric.horizontal_level, result.metric.reference_level), (1.5, 1.5))
        self.assertEqual(self.measure(waves, replace(test, method="rise")).verdict, "INCONCLUSIVE")

    def test_dat_import_uses_roles_and_reads_a_self_contained_file(self):
        fixture = FIXTURES / "01_i2c_ack"
        waveform = LocalWaveformSource(fixture).read_waveform("CH2")
        with tempfile.TemporaryDirectory() as output:
            root = Path(output)
            shutil.copyfile(fixture / "CH1.dat", root / "CH5_SCL.dat")
            shutil.copyfile(fixture / "CH1_hdr.dat", root / "CH5_SCL_hdr.dat")
            np.savetxt(root / "SDA_CH6.dat", np.c_[waveform.time, waveform.volts],
                       delimiter=",", header="Time (s),Voltage (V)", comments="")
            replay = LocalWaveformSource(root)
            self.assertEqual(replay.available_channels(), ["CH5", "CH6"])
            self.assertEqual(replay.signal_mapping, {"SCL": "CH5", "SDA": "CH6"})
            np.testing.assert_array_equal(replay.read_waveform("CH6").time, waveform.time)
            np.testing.assert_array_equal(replay.read_waveform("CH6").volts, waveform.volts)

    def test_crossings_reuse_step_and_existing_crossings(self):
        from hw_validation.analysis.i2c_timing import TimingAnalyzer
        cleaner = SignalCleaner(self.fixture("01_i2c_ack")["CH1"])
        with patch.object(cleaner, "_find_crossing", wraps=cleaner._find_crossing) as find:
            analyzer = TimingAnalyzer(cleaner)
            first = analyzer.signal_metrics(voltage_thresholds=(1., 2.))
            calls = find.call_count
            second = analyzer.signal_metrics(voltage_thresholds=(1., 2.))
        self.assertEqual(calls, 2 * len(cleaner.edges()))
        self.assertEqual(find.call_count, calls)
        self.assertEqual(first["high"], second["high"])

    def test_clipping_keeps_a_bound_and_cannot_pass(self):
        probe = replace(PROBES[1], source="CH4")
        waves = self.fixture("06_electrical_edges", ("CH4",))
        test = I2CTest("peak", "overshoot", "V", (("<=", 3.6),), "fixture", ("SDA",),
                       window_s=(10e-9, 26e-9), clip_high_v=3.6)
        result = self.measure(waves, test, [probe])
        self.assertEqual((result.verdict, result.metric.value, result.metric.bound), ("INCONCLUSIVE", 3.6, "lower"))
        self.assertEqual(self.measure(waves, replace(test, limits=(("<=", 3.5),)), [probe]).verdict, "FAIL")
        with tempfile.TemporaryDirectory() as output:
            source = I2CReplaySource(HANDOFF)
            read = source.read_waveform
            source.read_waveform = lambda channel: replace(read(channel), clipping=channel == "CH2")
            runner = MeasurementRunner(source, Path(output), lambda _: None)
            report = runner.run(PROBES)
            saved = LocalWaveformSource(report.parent).read_waveform("CH2")
            self.assertIs(saved.clipping, True)

    def test_raw_undershoot_and_high_excursion_keep_actual_gate(self):
        probe = replace(PROBES[1], source="CH2")
        waves = self.fixture("06_electrical_edges", ("CH2", "CH3"))
        peak = I2CTest("undershoot", "undershoot", "V", (("<=", .3),), "fixture", ("SDA",),
                       window_s=(27e-9, 39e-9), amplitude_mode="relative", reference_v=0.)
        result = self.measure(waves, peak, [probe])
        self.assertAlmostEqual(result.metric.value, .4)
        self.assertEqual(result.verdict, "FAIL")
        excursion = replace(peak, method="high_excursion_depth", window_s=(17e-9, 23e-9),
                            threshold_v=2.31, amplitude_mode="absolute", reference_v=None)
        target = [replace(probe, source="CH3")]
        depth = self.measure(waves, excursion, target)
        self.assertAlmostEqual(depth.metric.value, .21)
        duration = self.measure(waves, replace(excursion, method="high_excursion_duration",
                                               unit="ns", limits=(("<=", 1),)), target)
        self.assertAlmostEqual(duration.metric.value * 1e9, .365217, places=5)
        self.assertEqual(duration.verdict, "PASS")
        with tempfile.TemporaryDirectory() as output:
            runner = MeasurementRunner(LocalWaveformSource(FIXTURES / "06_electrical_edges"),
                                       Path(output), lambda _: None)
            report = runner.run(target, profile=replace(self.profile, tests=(excursion,)))
            self.assertTrue((report.parent / "images/test-001.png").is_file())


class ScopeReviewTest(unittest.TestCase):
    def setUp(self):
        self.scope = TekMSO64("TCPIP0::fixture::inst0::INSTR")
        self.visa = self.scope.scope = MagicMock()
        self.visa.timeout = 1000
        self.visa.chunk_size = 1024

    def test_readiness_and_new_record_require_scope_confirmation(self):
        self.visa.query.side_effect = ["ARMED", "1", "READY", "1", "0",
                                       "SAVE", "0", "1"]
        self.scope.arm_single_trigger(timeout_seconds=.5)
        capture = self.scope.wait_for_capture(threading.Event(), timeout_seconds=.5)
        self.assertEqual(capture, self.scope.capture_id)
        self.assertEqual(self.scope.capture_settings["acquisition_count"], "1")

        self.visa.query.side_effect = ["READY", "1", "0", "SAVE", "0", "0"]
        self.scope.arm_single_trigger(timeout_seconds=.5)
        with self.assertRaisesRegex(RuntimeError, "without confirming"):
            self.scope.wait_for_capture(threading.Event(), timeout_seconds=.5)
        self.assertIsNone(self.scope.capture_id)

    def test_stop_invalidates_pending_capture(self):
        self.visa.query.side_effect = ["READY", "1", "0"]
        self.scope.arm_single_trigger(timeout_seconds=.5)
        stop = threading.Event()
        stop.set()
        with self.assertRaisesRegex(TimeoutError, "stopped"):
            self.scope.wait_for_capture(stop)
        self.assertIsNone(self.scope.capture_id)

    def test_command_gate_rejects_trigger_before_traffic(self):
        self.visa.query.side_effect = ["READY", "1", "0", "SAVE", "0", "1"]
        self.scope.arm_single_trigger(timeout_seconds=.5)
        with self.assertRaisesRegex(RuntimeError, "before the board command"):
            self.scope.verify_ready_for_board()

    def test_live_truncated_record_is_rejected(self):
        self.scope.has_captured_waveform = lambda _: True
        self.scope._parse_wfmoutpre = lambda _: (1e-9, 0, 0, .1, 0, 0)
        self.visa.query.side_effect = ["29", "preamble"]
        self.visa.query_binary_values.return_value = np.arange(25, dtype=np.int8)
        with self.assertRaisesRegex(ValueError, "expected 29 samples, received 25"):
            self.scope.read_waveform("CH2")

    def test_physical_channel_discovery_uses_model(self):
        for model, count in (("MSO64B", 4), ("MSO66B", 6), ("MSO58B", 8)):
            self.assertEqual(len(self.scope.channels_from_identity(f"TEKTRONIX,{model},serial,firmware")), count)
        with self.assertRaisesRegex(ValueError, "physical channels"):
            self.scope.channels_from_identity("TEKTRONIX,Unknown,serial,firmware")


if __name__ == "__main__":
    unittest.main()
