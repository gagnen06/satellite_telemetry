# Standard library imports for CSV output, orbital math, deterministic randomness,
# timestamps, file paths, and local Mountain Time conversion
import csv
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# Reuse real ISS visibility propagation from main.py
from main import get_iss_visibility_mask


# Structured record storing ground-truth details for every intentional fault we inject
@dataclass
class InjectedAnomaly:
    timestamp_utc: str
    channel: str
    nominal_value: float
    injected_value: float
    reason: str


def get_start_utc(mt_tz: ZoneInfo) -> datetime:
    """Prompt for a Mountain Time start (YYYY-MM-DD HH:MM), or default to current UTC time."""
    # Capture current UTC time stripped of microseconds for clean 1-minute steps
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    prompt = (
        "Enter telemetry start time in Mountain Time (YYYY-MM-DD HH:MM), "
        "or press Enter for current time: "
    )
    user_input = input(prompt).strip()

    # Default to current time if the user presses Enter without typing a timestamp
    if not user_input:
        return now_utc

    try:
        # Interpret user input as local Mountain Time, then convert to UTC for uniform logging
        naive_dt = datetime.strptime(user_input, "%Y-%m-%d %H:%M")
        return naive_dt.replace(tzinfo=mt_tz).astimezone(timezone.utc)
    except ValueError:
        # Fall back gracefully instead of crashing if the user types an unexpected format
        print("Invalid format; defaulting to current time.")
        return now_utc


def generate_telemetry(
    start_utc: datetime,
    num_minutes: int = 24 * 60,
    seed: int = 42,
    pass_mask: list[bool] | None = None,
) -> tuple[list[dict[str, str | int | float | bool]], list[InjectedAnomaly]]:
    """Generate 1-minute simulated spacecraft telemetry and inject test anomalies."""
    # Seeded random generator ensures repeatable synthetic telemetry across test runs
    rng = random.Random(seed)
    mt_tz = ZoneInfo("America/Denver")
    rows: list[dict[str, str | int | float | bool]] = []
    anomalies: list[InjectedAnomaly] = []

    # Use real ISS pass mask if provided; otherwise fall back to sample minute ranges
    if pass_mask is None or len(pass_mask) != num_minutes + 1:
        fallback_windows = {
            *range(180, 188),
            *range(640, 647),
            *range(1120, 1128),
        }
        pass_mask = [idx in fallback_windows for idx in range(num_minutes + 1)]

    # Collect indices that fall inside an actual pass so we can test an anomaly during contact
    pass_indices = [idx for idx, active in enumerate(pass_mask) if active]
    in_pass_anomaly_idx = pass_indices[len(pass_indices) // 2] if pass_indices else 184

    # Planned fault injections: minute_index -> (channel_name, injected_value, description)
    anomaly_plan: dict[int, tuple[str, float, str]] = {
        in_pass_anomaly_idx: ("battery_temp_c", 46.5, "Simulated thermal spike during pass"),
        643: ("bus_voltage_v", 23.4, "Simulated under-voltage bus sag"),
        1125: ("pointing_error_deg", 1.85, "Simulated attitude pointing excursion"),
    }

    # Step minute-by-minute across the full 24-hour window (inclusive of end minute)
    for minute_idx in range(num_minutes + 1):
        dt_utc = start_utc + timedelta(minutes=minute_idx)
        dt_mt = dt_utc.astimezone(mt_tz)

        # True when ISS elevation > 0 deg from the ground station at this timestamp
        in_pass = pass_mask[minute_idx]

        # Approximate a ~92-minute low Earth orbit cycle (~58 min sunlit, ~34 min eclipse)
        orbit_phase = (minute_idx % 92) / 92.0
        in_sunlight = orbit_phase < (58.0 / 92.0)

        # Solar array current: near-zero in eclipse, sinusoidal + noise in sunlight
        solar_current_a = (
            round(
                max(
                    0.0,
                    14.5 + 1.2 * math.sin(2 * math.pi * orbit_phase) + rng.gauss(0, 0.25),
                ),
                2,
            )
            if in_sunlight
            else round(max(0.0, rng.gauss(0.05, 0.03)), 2)
        )

        # Regulated bus voltage: higher in sunlight, slightly lower in eclipse or active pass load
        bus_voltage_v = round(
            (28.4 if in_sunlight else 27.6)
            - (0.25 if in_pass else 0.0)
            + rng.gauss(0, 0.08),
            2,
        )

        # Battery temperature cycles smoothly around ~18 C across the orbit with minor noise
        battery_temp_c = round(
            18.0 + 5.5 * math.sin(2 * math.pi * orbit_phase - 0.6) + rng.gauss(0, 0.35),
            2,
        )

        # Pointing error stays small (tighter during active pass tracking) and non-negative
        pointing_error_deg = round(
            abs((0.04 if in_pass else 0.08) + rng.gauss(0, 0.02)),
            3,
        )

        # Assemble one telemetry frame/row for this minute
        row: dict[str, str | int | float | bool] = {
            "timestamp_utc": dt_utc.isoformat(),
            "timestamp_mt": dt_mt.strftime("%Y-%m-%d %H:%M:%S %Z"),
            "in_pass": in_pass,
            "in_sunlight": in_sunlight,
            "bus_voltage_v": bus_voltage_v,
            "solar_current_a": solar_current_a,
            "battery_temp_c": battery_temp_c,
            "pointing_error_deg": pointing_error_deg,
            "injected_anomaly": False,
        }

        # Overwrite the target channel at planned minutes to simulate off-nominal behavior
        if minute_idx in anomaly_plan:
            channel, bad_val, reason = anomaly_plan[minute_idx]
            nominal_val = float(row[channel])
            row[channel] = bad_val
            row["injected_anomaly"] = True

            # Save ground-truth metadata so our verifier can check detection accuracy later
            anomalies.append(
                InjectedAnomaly(
                    timestamp_utc=dt_utc.isoformat(),
                    channel=channel,
                    nominal_value=nominal_val,
                    injected_value=bad_val,
                    reason=reason,
                )
            )

        rows.append(row)

    return rows, anomalies


def save_telemetry_csv(
    rows: list[dict[str, str | int | float | bool]],
    output_path: Path,
) -> None:
    """Write telemetry rows to a CSV file."""
    # Create the parent directory (e.g., data/) automatically if it doesn't exist yet
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "timestamp_utc",
        "timestamp_mt",
        "in_pass",
        "in_sunlight",
        "bus_voltage_v",
        "solar_current_a",
        "battery_temp_c",
        "pointing_error_deg",
        "injected_anomaly",
    ]
    # Write header first, then each simulated telemetry row
    with output_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    # Configure Mountain Time for prompt parsing, fetch real ISS pass mask, and generate telemetry
    mt_tz = ZoneInfo("America/Denver")
    start_utc = get_start_utc(mt_tz)
    num_minutes = 24 * 60

    try:
        pass_mask = get_iss_visibility_mask(start_utc=start_utc, num_minutes=num_minutes)
    except Exception as exc:
        print(f"Warning: Could not fetch live ISS pass windows ({exc}); using fallback windows.")
        pass_mask = None

    rows, anomalies = generate_telemetry(
        start_utc=start_utc,
        num_minutes=num_minutes,
        pass_mask=pass_mask,
    )

    # Export dataset to CSV and print a verification summary of injected faults
    output_file = Path("data/simulated_telemetry.csv")
    save_telemetry_csv(rows, output_file)

    pass_minutes = sum(1 for r in rows if r["in_pass"])
    print(f"\nGenerated {len(rows)} telemetry records -> {output_file}")
    print(f"Active ISS pass minutes in log: {pass_minutes}")
    print(f"Injected {len(anomalies)} anomalies (ground truth for verification):")
    for item in anomalies:
        print(
            f"  - {item.timestamp_utc} | {item.channel}: "
            f"{item.nominal_value} -> {item.injected_value} ({item.reason})"
        )


# Only execute main() when this file is run directly, not when imported by another module
if __name__ == "__main__":
    main()