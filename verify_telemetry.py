# Standard library imports for reading/writing CSV logs, structured discrepancy records,
# and file path handling
import csv
from dataclasses import dataclass
from pathlib import Path


# Defines warning and critical thresholds for a single telemetry channel.
# Any bound set to None means that side (low or high) is unconstrained.
@dataclass(frozen=True)
class ChannelLimit:
    channel: str
    units: str
    warn_min: float | None = None
    warn_max: float | None = None
    crit_min: float | None = None
    crit_max: float | None = None


# Structured record for each out-of-limits observation found in the telemetry log
@dataclass
class Discrepancy:
    timestamp_utc: str
    timestamp_mt: str
    in_pass: bool
    channel: str
    value: float
    units: str
    severity: str  # "WARNING" or "CRITICAL"
    limit_rule: str
    injected_anomaly: bool


# Baseline spacecraft channel limits for verification testing
DEFAULT_LIMITS: dict[str, ChannelLimit] = {
    "bus_voltage_v": ChannelLimit(
        channel="bus_voltage_v",
        units="V",
        warn_min=26.5,
        warn_max=30.0,
        crit_min=25.0,
        crit_max=31.0,
    ),
    "solar_current_a": ChannelLimit(
        channel="solar_current_a",
        units="A",
        warn_min=0.0,
        warn_max=17.5,
        crit_min=-0.2,
        crit_max=19.0,
    ),
    "battery_temp_c": ChannelLimit(
        channel="battery_temp_c",
        units="C",
        warn_min=5.0,
        warn_max=32.0,
        crit_min=0.0,
        crit_max=40.0,
    ),
    "pointing_error_deg": ChannelLimit(
        channel="pointing_error_deg",
        units="deg",
        warn_min=None,
        warn_max=0.25,
        crit_min=None,
        crit_max=0.50,
    ),
}


def evaluate_value(value: float, limit: ChannelLimit) -> tuple[str, str] | None:
    """Evaluate a single numeric reading against critical and warning limits.

    Critical bounds are checked first so severe violations are not downgraded
    to warnings when a value crosses both thresholds.
    """
    # Check critical lower/upper bounds first
    if limit.crit_min is not None and value < limit.crit_min:
        return ("CRITICAL", f"< crit_min ({limit.crit_min} {limit.units})")
    if limit.crit_max is not None and value > limit.crit_max:
        return ("CRITICAL", f"> crit_max ({limit.crit_max} {limit.units})")

    # Check warning lower/upper bounds next
    if limit.warn_min is not None and value < limit.warn_min:
        return ("WARNING", f"< warn_min ({limit.warn_min} {limit.units})")
    if limit.warn_max is not None and value > limit.warn_max:
        return ("WARNING", f"> warn_max ({limit.warn_max} {limit.units})")

    return None


def parse_bool(raw: str | None) -> bool:
    """Safely convert CSV boolean text ('True'/'False') into a Python bool."""
    return (raw or "").strip().lower() == "true"


def verify_telemetry_rows(
    rows: list[dict[str, str]],
    limits: dict[str, ChannelLimit] = DEFAULT_LIMITS,
) -> tuple[list[Discrepancy], dict[str, int]]:
    """Verify all telemetry rows against channel limits and summarize results."""
    discrepancies: list[Discrepancy] = []
    injected_total = 0
    injected_flagged = 0

    for row in rows:
        ts_utc = row.get("timestamp_utc", "")
        ts_mt = row.get("timestamp_mt", "")
        in_pass = parse_bool(row.get("in_pass"))
        is_injected = parse_bool(row.get("injected_anomaly"))

        if is_injected:
            injected_total += 1

        row_had_violation = False

        # Check every configured telemetry channel present in the CSV row
        for channel_name, limit in limits.items():
            if channel_name not in row or row[channel_name] == "":
                continue

            val = float(row[channel_name])
            result = evaluate_value(val, limit)

            if result is not None:
                severity, rule_desc = result
                row_had_violation = True
                discrepancies.append(
                    Discrepancy(
                        timestamp_utc=ts_utc,
                        timestamp_mt=ts_mt,
                        in_pass=in_pass,
                        channel=channel_name,
                        value=val,
                        units=limit.units,
                        severity=severity,
                        limit_rule=rule_desc,
                        injected_anomaly=is_injected,
                    )
                )

        if is_injected and row_had_violation:
            injected_flagged += 1

    summary = {
        "total_rows": len(rows),
        "total_discrepancies": len(discrepancies),
        "warning_count": sum(1 for d in discrepancies if d.severity == "WARNING"),
        "critical_count": sum(1 for d in discrepancies if d.severity == "CRITICAL"),
        "injected_total": injected_total,
        "injected_flagged": injected_flagged,
        "unintended_discrepancies": sum(1 for d in discrepancies if not d.injected_anomaly),
    }
    return discrepancies, summary


def load_telemetry_csv(csv_path: Path) -> list[dict[str, str]]:
    """Load telemetry rows from a CSV file."""
    with csv_path.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_discrepancies_csv(discrepancies: list[Discrepancy], output_path: Path) -> None:
    """Write detected discrepancies to a CSV file for review or reporting."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "timestamp_utc",
        "timestamp_mt",
        "in_pass",
        "channel",
        "value",
        "units",
        "severity",
        "limit_rule",
        "injected_anomaly",
    ]
    with output_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for item in discrepancies:
            writer.writerow(
                {
                    "timestamp_utc": item.timestamp_utc,
                    "timestamp_mt": item.timestamp_mt,
                    "in_pass": item.in_pass,
                    "channel": item.channel,
                    "value": item.value,
                    "units": item.units,
                    "severity": item.severity,
                    "limit_rule": item.limit_rule,
                    "injected_anomaly": item.injected_anomaly,
                }
            )


def main() -> None:
    input_csv = Path("data/simulated_telemetry.csv")
    output_csv = Path("data/telemetry_discrepancies.csv")

    if not input_csv.exists():
        raise FileNotFoundError(
            f"Telemetry file not found at '{input_csv}'. Run telemetry_generator.py first."
        )

    rows = load_telemetry_csv(input_csv)
    discrepancies, summary = verify_telemetry_rows(rows)
    save_discrepancies_csv(discrepancies, output_csv)

    print(f"Verified {summary['total_rows']} telemetry rows from {input_csv}")
    print(
        f"Discrepancies found: {summary['total_discrepancies']} "
        f"({summary['critical_count']} CRITICAL, {summary['warning_count']} WARNING)"
    )
    print(
        f"Injected anomalies caught: {summary['injected_flagged']}/{summary['injected_total']} | "
        f"Other out-of-limit rows: {summary['unintended_discrepancies']}"
    )
    print(f"Discrepancy report saved -> {output_csv}\n")

    for d in discrepancies:
        pass_tag = "IN PASS" if d.in_pass else "OUT OF PASS"
        inj_tag = " [INJECTED]" if d.injected_anomaly else ""
        print(
            f"  [{d.severity}] {d.timestamp_mt} ({pass_tag}) | "
            f"{d.channel} = {d.value} {d.units} ({d.limit_rule}){inj_tag}"
        )


# Only run main() when executed directly so functions can be imported by tests or reports
if __name__ == "__main__":
    main()