"""Regenerate the synthetic Tektronix Mathcad/MATLAB waveform fixtures."""

import json
from math import nan
from pathlib import Path


def write_column(path, values):
    column = "".join(f"{value:.10g}\r\n" for value in values)
    path.write_bytes(column.encode("ascii"))


def write_channel(
    folder, channel, samples, step_ns, start_ns=0, *, declared_points=None
):
    folder.mkdir(parents=True, exist_ok=True)
    write_column(folder / f"{channel}.dat", samples)

    trigger_index, remainder_ns = divmod(-start_ns, step_ns)
    point_count = len(samples) if declared_points is None else declared_points
    write_column(
        folder / f"{channel}_hdr.dat",
        (point_count, step_ns * 1e-9, trigger_index, remainder_ns / step_ns, start_ns * 1e-9),
    )


def sample_signal(points, count, step_ns=1, start_ns=0):
    """Sample a piecewise-linear voltage trace, holding its last value."""
    samples = []
    segment = 0
    for i in range(count):
        time_ns = start_ns + i * step_ns
        while segment + 1 < len(points) and points[segment + 1][0] <= time_ns:
            segment += 1
        left_t, voltage = points[segment]
        if segment + 1 < len(points):
            right_t, right_v = points[segment + 1]
            voltage += (right_v - voltage) * (time_ns - left_t) / (right_t - left_t)
        samples.append(voltage)
    return samples


def i2c_samples(transfers):
    """Generate 400 kHz I2C with a 100 ns ramp centered on each scheduled edge."""
    clock_edges, data_edges = [], []
    start_ns, step_ns = -500, 50
    time_ns = 0
    for index, (address_byte, data_byte, data_ack_bit) in enumerate(transfers):
        data_edges.append((time_ns, 0))  # START or repeated START, with SCL high
        time_ns += 600
        clock_edges.append((time_ns, 0))
        for byte, ack_bit in ((address_byte, 0), (data_byte, data_ack_bit)):
            bits = [(byte >> bit) & 1 for bit in range(7, -1, -1)]
            for bit in (*bits, ack_bit):
                data_edges.append((time_ns + 400, 3 * bit))
                clock_edges.extend(((time_ns + 1250, 3), (time_ns + 2500, 0)))
                time_ns += 2500

        # Release SDA before the next START, or hold it low to prepare STOP.
        last_transfer = index == len(transfers) - 1
        data_edges.append((time_ns + 400, 0 if last_transfer else 3))
        clock_edges.append((time_ns + 1250, 3))
        time_ns += 1800

    data_edges.append((time_ns, 3))  # STOP, with SCL high
    count = (time_ns + 1000 - start_ns) // step_ns + 1
    channels = []
    for edges in (clock_edges, data_edges):
        points = [(start_ns, 3)]
        for edge_ns, voltage in edges:
            previous = points[-1][1]
            if voltage != previous:
                points.extend(((edge_ns - 50, previous), (edge_ns + 50, voltage)))
        channels.append(sample_signal(points, count, step_ns, start_ns))
    return channels


def generate(root, handoff):
    for case, transfers in (
        ("01_i2c_ack", [(0xA0, 0xA5, 0)]),
        ("02_i2c_restart_nack", [(0xA0, 0x10, 0), (0xA1, 0x3C, 1)]),
    ):
        scl, sda = i2c_samples(transfers)
        write_channel(root / case, "CH1", scl, 50, -500)
        write_channel(root / case, "CH2", sda, 50, -500)

    channels = handoff["capture"]["channels"]
    scl = channels["CH1"]["samples_v"]
    sda = channels["CH2"]["samples_v"]
    handoff_step_ns = channels["CH1"]["dt_s"] * 1e9
    write_channel(root / "03_i2c_partial_80ns", "CH1", scl, handoff_step_ns)
    write_channel(root / "03_i2c_partial_80ns", "CH2", sda, handoff_step_ns)

    # Advance the second SDA transition by one sample, from 410 to 390 ns.
    sda_at_limit = sda.copy()
    sda_at_limit[20] = sda_at_limit[21]
    write_channel(root / "04_i2c_setup_at_limit", "CH1", scl, handoff_step_ns)
    write_channel(root / "04_i2c_setup_at_limit", "CH2", sda_at_limit, handoff_step_ns)

    write_channel(root / "05_i2c_missing_sda", "CH1", scl, handoff_step_ns)
    write_channel(root / "05_i2c_missing_sda", "CH3", [1.8] * len(scl), handoff_step_ns)

    electrical = root / "06_electrical_edges"
    shapes = {
        "CH1": [(0, 0), (10, 0), (12, 1.5), (13, 1.5), (15, 3), (30, 3),
                (32, 1.5), (33, 1.5), (35, 0), (40, 0), (42, 1.5), (44, 0)],
        "CH2": [(0, 0), (6, 0), (8, 2), (10, 1), (12, 3.8), (14, 2.7),
                (18, 3), (27, 3), (30, -0.4), (32, 0.2), (36, 0)],
        "CH3": [(0, 3.25), (19, 3.25), (20, 2.1), (21, 3.25)],
        "CH4": [(0, 0), (8, 0), (12, 4.2), (16, 4.2), (20, 3), (34, 3), (38, 0)],
        "CH5": [(0, 0.2)],
        "CH6": [(0, 0.2), (8, 0.2), (12, 1.8), (28, 1.8), (32, 0.2)],
    }
    for channel, points in shapes.items():
        samples = sample_signal(points, 51)
        if channel == "CH4":
            samples = [min(voltage, 3.6) for voltage in samples]
        write_channel(electrical, channel, samples, 1)

    timebase = root / "07_mixed_timebase"
    write_channel(timebase, "CH1", [0] * 6 + [3] * 14, 10, -42.5)
    write_channel(timebase, "CH4", [0] * 13 + [3] * 27, 5, -37.5)

    long_capture = root / "08_eight_channels"
    count = 32768
    for number in range(1, 8):
        period = 128 * number
        samples = [
            3 if (i + 13 * number) % period >= period // 2 else 0 for i in range(count)
        ]
        write_channel(long_capture, f"CH{number}", samples, 2, -4096)
    spike = [0] * count
    spike[16387] = 3
    write_channel(long_capture, "CH8", spike, 2, -4096)

    truncated = root / "09_truncated_data"
    write_channel(truncated, "CH1", scl, handoff_step_ns)
    write_channel(truncated, "CH2", sda[:-4], handoff_step_ns, declared_points=len(sda))

    nonfinite = root / "10_nonfinite_sample"
    write_channel(nonfinite, "CH1", scl, handoff_step_ns)
    invalid_sda = sda.copy()
    invalid_sda[20] = nan
    write_channel(nonfinite, "CH2", invalid_sda, handoff_step_ns)

    missing_header = root / "11_missing_header"
    write_channel(missing_header, "CH1", scl, handoff_step_ns)
    write_column(missing_header / "CH2.dat", sda)


if __name__ == "__main__":
    fixture_dir = Path(__file__).resolve().parent
    contract = fixture_dir.parents[2] / "specs/001-hardware-validation/contracts/i2c-handoff.json"
    generate(fixture_dir, json.loads(contract.read_text(encoding="utf-8")))
