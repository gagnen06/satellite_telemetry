# Standard library imports for CSV reading, timestamp parsing, and file paths
import csv
from datetime import datetime
from pathlib import Path

# Third-party plotting library for multi-panel time-series visualization
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

# Reuse threshold definitions from verify_telemetry.py so plot limit lines match checks
from verify_telemetry import DEFAULT_LIMITS, parse_bool


def load_telemetry_series(csv_path: Path) -> dict[str, list]:
    """Load timestamps, pass mask, and telemetry channels from simulated_telemetry.csv."""
    timestamps_utc: list[datetime] = []
    in_pass_list: list[bool] = []
    channels: dict[str, list[float]] = {
        "bus_voltage_v": [],
        "solar_current_a": [],
        "battery_temp_c": [],
        "pointing_error_deg": [],
    }

    with csv_path.open("r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            dt_utc = datetime.fromisoformat(row["timestamp_utc"])
            timestamps_utc.append(dt_utc)
            in_pass_list.append(parse_bool(row.get("in_pass")))

            for ch in channels:
                channels[ch].append(float(row[ch]))

    return {
        "timestamps_utc": timestamps_utc,
        "in_pass": in_pass_list,
        "channels": channels,
    }


def load_discrepancy_points(
    csv_path: Path,
) -> dict[str, tuple[list[datetime], list[float]]]:
    """Load discrepancy points grouped by channel if telemetry_discrepancies.csv exists."""
    points: dict[str, tuple[list[datetime], list[float]]] = {
        "bus_voltage_v": ([], []),
        "solar_current_a": ([], []),
        "battery_temp_c": ([], []),
        "pointing_error_deg": ([], []),
    }
    if not csv_path.exists():
        return points

    with csv_path.open("r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            ch = row.get("channel", "")
            if ch in points:
                dt_utc = datetime.fromisoformat(row["timestamp_utc"])
                val = float(row["value"])
                points[ch][0].append(dt_utc)
                points[ch][1].append(val)

    return points


def get_pass_spans(
    timestamps: list[datetime],
    in_pass_list: list[bool],
) -> list[tuple[datetime, datetime]]:
    """Convert boolean per-minute pass flags into (start_dt, end_dt) shading intervals."""
    spans: list[tuple[datetime, datetime]] = []
    active = False
    span_start = timestamps[0] if timestamps else None

    for idx, (ts, active_flag) in enumerate(zip(timestamps, in_pass_list)):
        if active_flag and not active:
            active = True
            span_start = ts
        elif not active_flag and active and span_start is not None:
            spans.append((span_start, timestamps[idx - 1]))
            active = False

    if active and span_start is not None and timestamps:
        spans.append((span_start, timestamps[-1]))

    return spans


def add_limit_lines(ax, channel_name: str) -> None:
    """Draw dashed warning and critical threshold lines from DEFAULT_LIMITS if defined."""
    limit = DEFAULT_LIMITS.get(channel_name)
    if limit is None:
        return

    for bound, label, style in [
        (limit.warn_min, "Warn", "--"),
        (limit.warn_max, "Warn", "--"),
        (limit.crit_min, "Crit", ":"),
        (limit.crit_max, "Crit", ":"),
    ]:
        if bound is not None:
            ax.axhline(bound, linestyle=style, linewidth=1.0, alpha=0.7, label=label)


def plot_telemetry(
    telemetry_csv: Path = Path("data/simulated_telemetry.csv"),
    discrepancies_csv: Path = Path("data/telemetry_discrepancies.csv"),
    output_png: Path = Path("data/telemetry_overview.png"),
) -> None:
    """Create a 4-panel telemetry plot with ISS pass windows highlighted."""
    if not telemetry_csv.exists():
        raise FileNotFoundError(
            f"Telemetry CSV not found at '{telemetry_csv}'. Run telemetry_generator.py first."
        )

    data = load_telemetry_series(telemetry_csv)
    # Convert to local timezone matching the machine/environment display while plotting ordered times
    timestamps_local = [dt.astimezone() for dt in data["timestamps_utc"]]
    in_pass_list = data["in_pass"]
    channels = data["channels"]
    disc_points = load_discrepancy_points(discrepancies_csv)
    pass_spans = get_pass_spans(timestamps_local, in_pass_list)

    plot_specs = [
        ("bus_voltage_v", "Bus Voltage (V)", "Bus Voltage"),
        ("solar_current_a", "Solar Current (A)", "Solar Array Current"),
        ("battery_temp_c", "Battery Temp (C)", "Battery Temperature"),
        ("pointing_error_deg", "Pointing Error (deg)", "Attitude Pointing Error"),
    ]

    fig, axes = plt.subplots(
        nrows=4,
        ncols=1,
        sharex=True,
        figsize=(12, 9),
        constrained_layout=True,
    )

    tz_label = timestamps_local[0].tzname() or "Local"
    fig.suptitle(
        f"Spacecraft Telemetry Overview & ISS Pass Windows ({tz_label})",
        fontsize=13,
        fontweight="bold",
    )

    for idx, (ax, (ch_key, y_label, subplot_title)) in enumerate(zip(axes, plot_specs)):
        y_vals = channels[ch_key]
        ax.plot(timestamps_local, y_vals, linewidth=1.2, label=ch_key)

        # Shade every active ISS pass window across the subplot
        for span_idx, (start_dt, end_dt) in enumerate(pass_spans):
            ax.axvspan(
                start_dt,
                end_dt,
                alpha=0.18,
                label="ISS Pass" if span_idx == 0 else None,
            )

        # Overlay warning/critical reference lines and highlight flagged discrepancy points
        add_limit_lines(ax, ch_key)
        disc_x_utc, disc_y = disc_points[ch_key]
        if disc_x_utc:
            disc_x_local = [dt.astimezone() for dt in disc_x_utc]
            ax.scatter(
                disc_x_local,
                disc_y,
                s=45,
                zorder=5,
                marker="o",
                facecolors="none",
                linewidth=1.6,
                label="Discrepancy",
            )

        ax.set_ylabel(y_label)
        ax.set_title(subplot_title, loc="left", fontsize=10, fontweight="bold")
        ax.grid(True, linestyle="--", alpha=0.35)

        # Deduplicate legend entries while keeping order clean
        handles, labels = ax.get_legend_handles_labels()
        unique_items: dict[str, object] = {}
        for h, lbl in zip(handles, labels):
            if lbl and lbl not in unique_items:
                unique_items[lbl] = h
        if unique_items:
            ax.legend(
                unique_items.values(),
                unique_items.keys(),
                loc="upper right",
                fontsize=8,
                ncol=2,
            )

    # Format time axis ticks cleanly for a 24-hour span
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
    axes[-1].set_xlabel(f"Time ({tz_label})")
    fig.autofmt_xdate()

    output_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_png, dpi=150)
    print(f"Saved telemetry plot -> {output_png}")
    plt.show()


def main() -> None:
    plot_telemetry()


if __name__ == "__main__":
    main()