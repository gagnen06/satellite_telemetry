# Standard library imports for timestamps, file output paths, and Mountain Time formatting
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# Import orbital propagation from main.py, telemetry simulation from telemetry_generator.py,
# and limit verification from verify_telemetry.py
from main import ELEVATION_M, LAT_DEG, LON_DEG, get_target_start_utc, propagate_iss_window
from telemetry_generator import InjectedAnomaly, generate_telemetry, save_telemetry_csv
from verify_telemetry import save_discrepancies_csv, verify_telemetry_rows


def format_pass_windows(
    datetimes_utc: list[datetime],
    alt_deg_list: list[float],
    az_deg_list: list[float],
    dist_km_list: list[float],
    mt_tz: ZoneInfo,
) -> list[str]:
    """Group contiguous above-horizon 1-minute samples into readable pass summaries."""
    passes: list[str] = []
    in_window = False
    start_idx = 0
    peak_alt = -1.0
    peak_idx = 0

    for idx, alt_deg in enumerate(alt_deg_list):
        if alt_deg > 0.0 and not in_window:
            # Enter a new pass window
            in_window = True
            start_idx = idx
            peak_alt = alt_deg
            peak_idx = idx
        elif alt_deg > 0.0 and in_window:
            # Track maximum elevation reached during the current pass
            if alt_deg > peak_alt:
                peak_alt = alt_deg
                peak_idx = idx
        elif alt_deg <= 0.0 and in_window:
            # Close the active pass window at the previous visible sample
            end_idx = idx - 1
            rise_mt = datetimes_utc[start_idx].astimezone(mt_tz).strftime("%Y-%m-%d %H:%M:%S %Z")
            peak_mt = datetimes_utc[peak_idx].astimezone(mt_tz).strftime("%H:%M:%S")
            set_mt = datetimes_utc[end_idx].astimezone(mt_tz).strftime("%H:%M:%S %Z")
            passes.append(
                f"Pass {len(passes) + 1}: {rise_mt} -> Set {set_mt} | "
                f"Peak El {peak_alt:5.2f} deg at {peak_mt} | "
                f"Peak Az {az_deg_list[peak_idx]:6.2f} deg | "
                f"Min Range {min(dist_km_list[start_idx:end_idx + 1]):7.1f} km"
            )
            in_window = False

    # Handle case where visibility is still above horizon at the final sample
    if in_window:
        end_idx = len(alt_deg_list) - 1
        rise_mt = datetimes_utc[start_idx].astimezone(mt_tz).strftime("%Y-%m-%d %H:%M:%S %Z")
        peak_mt = datetimes_utc[peak_idx].astimezone(mt_tz).strftime("%H:%M:%S")
        set_mt = datetimes_utc[end_idx].astimezone(mt_tz).strftime("%H:%M:%S %Z")
        passes.append(
            f"Pass {len(passes) + 1} (ongoing at window end): {rise_mt} -> {set_mt} | "
            f"Peak El {peak_alt:5.2f} deg at {peak_mt} | "
            f"Peak Az {az_deg_list[peak_idx]:6.2f} deg | "
            f"Min Range {min(dist_km_list[start_idx:end_idx + 1]):7.1f} km"
        )

    return passes


def build_final_conclusion(
    sat_name: str,
    start_utc: datetime,
    num_minutes: int,
    datetimes_utc: list[datetime],
    alt_deg_list: list[float],
    az_deg_list: list[float],
    dist_km_list: list[float],
    anomalies: list[InjectedAnomaly],
    summary: dict[str, int],
    mt_tz: ZoneInfo,
) -> str:
    """Assemble all orbital, simulation, and limit-verification findings into one report."""
    end_utc = start_utc + timedelta(minutes=num_minutes)
    start_mt_str = start_utc.astimezone(mt_tz).strftime("%Y-%m-%d %H:%M:%S %Z")
    end_mt_str = end_utc.astimezone(mt_tz).strftime("%Y-%m-%d %H:%M:%S %Z")

    visible_intervals = sum(1 for alt_deg in alt_deg_list if alt_deg > 0.0)
    pass_lines = format_pass_windows(
        datetimes_utc, alt_deg_list, az_deg_list, dist_km_list, mt_tz
    )

    lines: list[str] = [
        "=" * 78,
        "FINAL SATELLITE & TELEMETRY VERIFICATION SUMMARY",
        "=" * 78,
        f"Satellite / NORAD     : {sat_name} (ID 25544)",
        f"Ground Station (CO)   : ({LAT_DEG:.2f} deg, {LON_DEG:.2f} deg), Elev {ELEVATION_M:.1f} m",
        f"Analysis Window (MT)  : {start_mt_str}  -->  {end_mt_str}",
        f"Analysis Window (UTC) : {start_utc.isoformat()}  -->  {end_utc.isoformat()}",
        "",
        "--- 1. ORBITAL VISIBILITY SUMMARY ---",
        f"Above-Horizon Samples  : {visible_intervals} min (1-min cadence across {num_minutes + 1} samples)",
        f"Discrete Pass Windows : {len(pass_lines)}",
    ]

    if pass_lines:
        lines.extend(f"  {p}" for p in pass_lines)
    else:
        lines.append("  No above-horizon ISS passes occurred in this 24-hour window.")

    lines.extend(
        [
            "",
            "--- 2. TELEMETRY & LIMIT VERIFICATION SUMMARY ---",
            f"Telemetry Frames Logged : {summary['total_rows']}",
            f"Injected Ground-Truth   : {summary['injected_total']} planned anomalies",
            f"Injected Faults Caught  : {summary['injected_flagged']}/{summary['injected_total']}",
            f"Total Discrepancies     : {summary['total_discrepancies']} "
            f"({summary['critical_count']} CRITICAL, {summary['warning_count']} WARNING)",
            f"Unintended Crossings    : {summary['unintended_discrepancies']}",
            "",
            "--- 3. INJECTED ANOMALY LOG ---",
        ]
    )

    for item in anomalies:
        item_mt = datetime.fromisoformat(item.timestamp_utc).astimezone(mt_tz).strftime(
            "%Y-%m-%d %H:%M:%S %Z"
        )
        lines.append(
            f"  - {item_mt} ({item.timestamp_utc}) | {item.channel}: "
            f"{item.nominal_value} -> {item.injected_value} | {item.reason}"
        )

    lines.append("=" * 78)
    return "\n".join(lines)


def main() -> None:
    mt_tz = ZoneInfo("America/Denver")
    start_utc = get_target_start_utc(mt_tz)
    num_minutes = 24 * 60

    # Step 1: Propagate ISS visibility and pass geometry
    sat_name, datetimes_utc, alt_deg_list, az_deg_list, dist_km_list = propagate_iss_window(
        start_utc=start_utc,
        num_minutes=num_minutes,
    )
    pass_mask = [alt_deg > 0.0 for alt_deg in alt_deg_list]

    # Step 2: Generate simulated spacecraft telemetry using actual pass windows
    rows, anomalies = generate_telemetry(
        start_utc=start_utc,
        num_minutes=num_minutes,
        pass_mask=pass_mask,
    )
    telemetry_path = Path("data/simulated_telemetry.csv")
    save_telemetry_csv(rows, telemetry_path)

    # Step 3: Verify telemetry rows against warning and critical limits
    string_rows = [{k: str(v) for k, v in r.items()} for r in rows]
    discrepancies, summary = verify_telemetry_rows(string_rows)
    discrepancies_path = Path("data/telemetry_discrepancies.csv")
    save_discrepancies_csv(discrepancies, discrepancies_path)

    # Build and print the consolidated final conclusion block, and save a copy to disk
    report_text = build_final_conclusion(
        sat_name=sat_name,
        start_utc=start_utc,
        num_minutes=num_minutes,
        datetimes_utc=datetimes_utc,
        alt_deg_list=alt_deg_list,
        az_deg_list=az_deg_list,
        dist_km_list=dist_km_list,
        anomalies=anomalies,
        summary=summary,
        mt_tz=mt_tz,
    )
    print(f"\n{report_text}")

    summary_path = Path("data/verification_summary.txt")
    summary_path.write_text(report_text, encoding="utf-8")
    print(f"\nSaved artifacts: {telemetry_path}, {discrepancies_path}, {summary_path}")


# Execute only when invoked directly
if __name__ == "__main__":
    main()