# Standard library imports for scenario definitions, math/orbital constants, and timestamps
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from main import get_target_start_utc
from verify_telemetry import DEFAULT_LIMITS, evaluate_value

# Earth gravitational parameter (km^3/s^2) and mean Earth radius (km) for simplified LEO modeling
MU_EARTH_KM3_S2 = 398600.4418
R_EARTH_KM = 6371.0


@dataclass
class ScenarioResult:
    scenario_name: str
    summary_lines: list[str]


def prompt_float_optional(prompt_text: str) -> float | None:
    """Prompt for a float value; return None if left blank or invalid."""
    raw = input(prompt_text).strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        print(f"  Ignoring invalid number '{raw}'.")
        return None


def evaluate_custom_measurements(measurements: dict[str, float]) -> list[str]:
    """Check user-supplied channel values against DEFAULT_LIMITS and format verdicts."""
    lines: list[str] = []
    for channel_name, val in measurements.items():
        limit = DEFAULT_LIMITS.get(channel_name)
        if limit is None:
            lines.append(f"  {channel_name} = {val}: Unknown channel (no limit defined)")
            continue

        verdict = evaluate_value(val, limit)
        if verdict is None:
            lines.append(
                f"  [OK / NOMINAL] {channel_name} = {val} {limit.units} "
                f"(within warning/critical bounds)"
            )
        else:
            severity, rule_desc = verdict
            lines.append(
                f"  [{severity}] {channel_name} = {val} {limit.units} ({rule_desc})"
            )
    return lines


def interactive_measurement_check() -> None:
    """Prompt the user for custom telemetry values and report whether each is OK or a discrepancy."""
    print("\n--- CUSTOM MEASUREMENT DISCREPANCY CHECK (Press Enter to skip any channel) ---")
    entered: dict[str, float] = {}

    for ch_name, limit in DEFAULT_LIMITS.items():
        val = prompt_float_optional(f"  Enter {ch_name} ({limit.units}): ")
        if val is not None:
            entered[ch_name] = val

    if not entered:
        print("  No custom measurements entered.")
        return

    print("\n  Measurement Evaluation Results:")
    for line in evaluate_custom_measurements(entered):
        print(line)


def _run_thermal_trajectory(
    start_utc: datetime,
    initial_temp_c: float,
    equilibrium_temp_c: float,
    safe_temp_c: float,
    tau_minutes: float,
    recovery_tau_minutes: float,
    duration_minutes: int,
    warn_max_c: float,
    crit_max_c: float,
    safe_mode_trigger_min: int | None = None,
    command_latency_min: int = 2,
) -> tuple[datetime | None, datetime | None, float, datetime | None]:
    """Simulate thermal evolution with an optional safe-mode recovery trigger.

    Returns:
        (time_to_warn, time_to_crit, peak_temp_c, effective_safe_mode_utc)
    """
    temp = initial_temp_c
    time_to_warn: datetime | None = None
    time_to_crit: datetime | None = None
    max_temp = temp

    effective_min = (
        safe_mode_trigger_min + max(0, command_latency_min)
        if safe_mode_trigger_min is not None
        else None
    )
    effective_utc = (
        start_utc + timedelta(minutes=effective_min)
        if effective_min is not None
        else None
    )

    for m in range(duration_minutes + 1):
        dt_utc = start_utc + timedelta(minutes=m)
        if temp > max_temp:
            max_temp = temp
        if time_to_warn is None and temp > warn_max_c:
            time_to_warn = dt_utc
        if time_to_crit is None and temp > crit_max_c:
            time_to_crit = dt_utc

        # Switch to safe-mode recovery once trigger + command latency have elapsed
        if effective_min is not None and m >= effective_min:
            target_temp = safe_temp_c
            tau = max(recovery_tau_minutes, 1e-6)
        else:
            target_temp = equilibrium_temp_c
            tau = max(tau_minutes, 1e-6)

        decay = 1.0 - math.exp(-1.0 / tau)
        temp = temp + (target_temp - temp) * decay

    return time_to_warn, time_to_crit, max_temp, effective_utc


def find_latest_safe_mode_thermal(
    start_utc: datetime,
    initial_temp_c: float = 20.0,
    equilibrium_temp_c: float = 68.0,
    safe_temp_c: float = 18.0,
    tau_minutes: float = 25.0,
    recovery_tau_minutes: float = 20.0,
    duration_minutes: int = 180,
    warn_max_c: float = 32.0,
    crit_max_c: float = 40.0,
    command_latency_min: int = 2,
) -> tuple[int | None, float]:
    """Find the latest trigger minute (t+0 = fault onset) that keeps temp <= crit_max_c.

    Returns:
        (latest_safe_trigger_min, peak_temp_at_latest_safe_or_t0)
    """
    _, crit_at_zero, peak_at_zero, _ = _run_thermal_trajectory(
        start_utc=start_utc,
        initial_temp_c=initial_temp_c,
        equilibrium_temp_c=equilibrium_temp_c,
        safe_temp_c=safe_temp_c,
        tau_minutes=tau_minutes,
        recovery_tau_minutes=recovery_tau_minutes,
        duration_minutes=duration_minutes,
        warn_max_c=warn_max_c,
        crit_max_c=crit_max_c,
        safe_mode_trigger_min=0,
        command_latency_min=command_latency_min,
    )
    if crit_at_zero is not None:
        return None, peak_at_zero

    latest_safe_min = 0
    best_peak = peak_at_zero

    for candidate_min in range(1, duration_minutes + 1):
        _, crit_dt, peak_c, _ = _run_thermal_trajectory(
            start_utc=start_utc,
            initial_temp_c=initial_temp_c,
            equilibrium_temp_c=equilibrium_temp_c,
            safe_temp_c=safe_temp_c,
            tau_minutes=tau_minutes,
            recovery_tau_minutes=recovery_tau_minutes,
            duration_minutes=duration_minutes,
            warn_max_c=warn_max_c,
            crit_max_c=crit_max_c,
            safe_mode_trigger_min=candidate_min,
            command_latency_min=command_latency_min,
        )
        if crit_dt is None:
            latest_safe_min = candidate_min
            best_peak = peak_c
        else:
            break

    return latest_safe_min, best_peak


def simulate_thermal_runaway(
    start_utc: datetime,
    mt_tz: ZoneInfo,
    initial_temp_c: float = 20.0,
    equilibrium_temp_c: float = 68.0,
    safe_temp_c: float = 18.0,
    tau_minutes: float = 25.0,
    recovery_tau_minutes: float = 20.0,
    duration_minutes: int = 180,
    warn_max_c: float = 32.0,
    crit_max_c: float = 40.0,
    command_latency_min: int = 2,
) -> ScenarioResult:
    """Predict temperature trajectory, time-to-limit, and latest safe-mode trigger window."""
    time_to_warn, time_to_crit, max_temp, _ = _run_thermal_trajectory(
        start_utc=start_utc,
        initial_temp_c=initial_temp_c,
        equilibrium_temp_c=equilibrium_temp_c,
        safe_temp_c=safe_temp_c,
        tau_minutes=tau_minutes,
        recovery_tau_minutes=recovery_tau_minutes,
        duration_minutes=duration_minutes,
        warn_max_c=warn_max_c,
        crit_max_c=crit_max_c,
        safe_mode_trigger_min=None,
        command_latency_min=command_latency_min,
    )

    latest_safe_min, safe_peak_c = find_latest_safe_mode_thermal(
        start_utc=start_utc,
        initial_temp_c=initial_temp_c,
        equilibrium_temp_c=equilibrium_temp_c,
        safe_temp_c=safe_temp_c,
        tau_minutes=tau_minutes,
        recovery_tau_minutes=recovery_tau_minutes,
        duration_minutes=duration_minutes,
        warn_max_c=warn_max_c,
        crit_max_c=crit_max_c,
        command_latency_min=command_latency_min,
    )

    warn_str = (
        time_to_warn.astimezone(mt_tz).strftime("%Y-%m-%d %H:%M:%S %Z")
        if time_to_warn
        else f"Not reached in {duration_minutes} min"
    )
    crit_str = (
        time_to_crit.astimezone(mt_tz).strftime("%Y-%m-%d %H:%M:%S %Z")
        if time_to_crit
        else f"Not reached in {duration_minutes} min"
    )

    if latest_safe_min is None:
        safe_mode_line = (
            f"Latest Safe-Mode Trigger         : INFEASIBLE (even at T+0 min with {command_latency_min} min lag, peak reaches {safe_peak_c:.2f} C > {crit_max_c:.1f} C)"
        )
    else:
        latest_dt_mt = (start_utc + timedelta(minutes=latest_safe_min)).astimezone(mt_tz)
        safe_mode_line = (
            f"Latest Safe-Mode Trigger         : T+{latest_safe_min} min ({latest_dt_mt.strftime('%H:%M:%S %Z')}) | "
            f"Latency {command_latency_min} min -> Peak {safe_peak_c:.2f} C (<= {crit_max_c:.1f} C)"
        )

    return ScenarioResult(
        scenario_name="Thermal Runaway (Heater Stuck-On / Fault Dissipation)",
        summary_lines=[
            f"Initial Temp / Fault Equilibrium : {initial_temp_c:.1f} C  -->  {equilibrium_temp_c:.1f} C (tau = {tau_minutes:.1f} min, safe target = {safe_temp_c:.1f} C)",
            f"Time to WARNING (> {warn_max_c:.1f} C)    : {warn_str}",
            f"Time to CRITICAL (> {crit_max_c:.1f} C)   : {crit_str}",
            f"Unmitigated Peak ({duration_minutes} min)  : {max_temp:.2f} C",
            safe_mode_line,
            "Projected Operational Impact     : Autonomous battery charge inhibit / non-essential payload shed at CRITICAL; earlier safe mode prevents threshold breach.",
        ],
    )


def _run_orbit_decay_trajectory(
    start_utc: datetime,
    initial_alt_km: float,
    delta_v_km_s: float,
    drag_decay_km_per_min: float,
    reentry_alt_km: float,
    max_minutes: int,
    safe_mode_trigger_min: int | None = None,
    command_latency_min: int = 2,
) -> tuple[float, datetime | None, float, float]:
    """Simulate simplified altitude decay with optional safe-mode stabilization.

    Safe mode here represents halting additional drag/burn degradation (e.g.,
    attitude drag-minimization / contingency propulsion hold) after command latency,
    keeping altitude above reentry_alt_km if triggered early enough.

    Returns:
        (post_burn_alt_km, reentry_time_utc, final_alt_km, post_burn_period_min)
    """
    r_km = R_EARTH_KM + initial_alt_km
    v_circ_km_s = math.sqrt(MU_EARTH_KM3_S2 / r_km)
    v_new_km_s = max(0.1, v_circ_km_s + delta_v_km_s)

    # Vis-viva equation for semi-major axis a: v^2 = mu * (2/r - 1/a)
    inv_a = (2.0 / r_km) - ((v_new_km_s ** 2) / MU_EARTH_KM3_S2)
    semi_major_axis_km = (1.0 / inv_a) if inv_a > 1e-9 else R_EARTH_KM
    alt_km = max(0.0, semi_major_axis_km - R_EARTH_KM)
    post_burn_alt_km = alt_km

    period_s = (
        2.0
        * math.pi
        * math.sqrt((max(semi_major_axis_km, R_EARTH_KM + 1.0) ** 3) / MU_EARTH_KM3_S2)
    )
    post_burn_period_min = period_s / 60.0

    effective_min = (
        safe_mode_trigger_min + max(0, command_latency_min)
        if safe_mode_trigger_min is not None
        else None
    )

    reentry_time: datetime | None = None
    final_alt_km = alt_km

    for m in range(max_minutes + 1):
        dt_utc = start_utc + timedelta(minutes=m)
        final_alt_km = alt_km

        if alt_km <= reentry_alt_km and reentry_time is None:
            reentry_time = dt_utc
            break

        # Once safe mode is active, halt further decay in this simplified model
        if effective_min is not None and m >= effective_min:
            continue

        density_factor = math.exp(max(0.0, (initial_alt_km - alt_km) / 150.0))
        alt_km = max(0.0, alt_km - drag_decay_km_per_min * min(density_factor, 5.0))

    return post_burn_alt_km, reentry_time, final_alt_km, post_burn_period_min


def find_latest_safe_mode_orbit(
    start_utc: datetime,
    initial_alt_km: float = 408.0,
    delta_v_km_s: float = -0.12,
    drag_decay_km_per_min: float = 0.08,
    reentry_alt_km: float = 100.0,
    max_minutes: int = 360,
    command_latency_min: int = 2,
) -> tuple[int | None, float]:
    """Find latest trigger minute where altitude stays above reentry_alt_km across horizon."""
    _, reentry_at_zero, final_at_zero, _ = _run_orbit_decay_trajectory(
        start_utc=start_utc,
        initial_alt_km=initial_alt_km,
        delta_v_km_s=delta_v_km_s,
        drag_decay_km_per_min=drag_decay_km_per_min,
        reentry_alt_km=reentry_alt_km,
        max_minutes=max_minutes,
        safe_mode_trigger_min=0,
        command_latency_min=command_latency_min,
    )
    if reentry_at_zero is not None:
        return None, final_at_zero

    latest_safe_min = 0
    best_final_alt = final_at_zero

    for candidate_min in range(1, max_minutes + 1):
        _, reentry_dt, final_alt, _ = _run_orbit_decay_trajectory(
            start_utc=start_utc,
            initial_alt_km=initial_alt_km,
            delta_v_km_s=delta_v_km_s,
            drag_decay_km_per_min=drag_decay_km_per_min,
            reentry_alt_km=reentry_alt_km,
            max_minutes=max_minutes,
            safe_mode_trigger_min=candidate_min,
            command_latency_min=command_latency_min,
        )
        if reentry_dt is None:
            latest_safe_min = candidate_min
            best_final_alt = final_alt
        else:
            break

    return latest_safe_min, best_final_alt


def simulate_orbit_decay(
    start_utc: datetime,
    mt_tz: ZoneInfo,
    initial_alt_km: float = 408.0,
    delta_v_km_s: float = -0.12,
    drag_decay_km_per_min: float = 0.08,
    reentry_alt_km: float = 100.0,
    max_minutes: int = 360,
    command_latency_min: int = 2,
) -> ScenarioResult:
    """Predict simplified altitude trajectory, reentry timing, and latest safe-mode trigger."""
    r_km = R_EARTH_KM + initial_alt_km
    v_circ_km_s = math.sqrt(MU_EARTH_KM3_S2 / r_km)

    post_burn_alt_km, reentry_time, final_alt_km, post_burn_period_min = _run_orbit_decay_trajectory(
        start_utc=start_utc,
        initial_alt_km=initial_alt_km,
        delta_v_km_s=delta_v_km_s,
        drag_decay_km_per_min=drag_decay_km_per_min,
        reentry_alt_km=reentry_alt_km,
        max_minutes=max_minutes,
        safe_mode_trigger_min=None,
        command_latency_min=command_latency_min,
    )

    latest_safe_min, safe_final_alt = find_latest_safe_mode_orbit(
        start_utc=start_utc,
        initial_alt_km=initial_alt_km,
        delta_v_km_s=delta_v_km_s,
        drag_decay_km_per_min=drag_decay_km_per_min,
        reentry_alt_km=reentry_alt_km,
        max_minutes=max_minutes,
        command_latency_min=command_latency_min,
    )

    reentry_str = (
        reentry_time.astimezone(mt_tz).strftime("%Y-%m-%d %H:%M:%S %Z")
        if reentry_time
        else f"Not reached within {max_minutes} min"
    )

    if latest_safe_min is None:
        safe_mode_line = (
            f"Latest Safe-Mode Trigger         : INFEASIBLE (even at T+0 min with {command_latency_min} min lag, alt drops to {safe_final_alt:.1f} km <= {reentry_alt_km:.0f} km)"
        )
    else:
        latest_dt_mt = (start_utc + timedelta(minutes=latest_safe_min)).astimezone(mt_tz)
        safe_mode_line = (
            f"Latest Safe-Mode Trigger         : T+{latest_safe_min} min ({latest_dt_mt.strftime('%H:%M:%S %Z')}) | "
            f"Latency {command_latency_min} min -> Holds at {safe_final_alt:.1f} km (> {reentry_alt_km:.0f} km)"
        )

    return ScenarioResult(
        scenario_name="Orbit Departure / Decay (Retro Delta-V or Severe Drag)",
        summary_lines=[
            f"Initial Alt & Circular Speed     : {initial_alt_km:.1f} km | {v_circ_km_s:.3f} km/s",
            f"Post-Burn Alt & Est. Period      : {post_burn_alt_km:.1f} km (delta-v {delta_v_km_s:+.3f} km/s) | {post_burn_period_min:.1f} min",
            f"Reentry Interface ({reentry_alt_km:.0f} km)    : {reentry_str}",
            f"Unmitigated Alt at {max_minutes} min     : {final_alt_km:.1f} km",
            safe_mode_line,
            "Projected Operational Impact     : Loss of nominal pass schedule, telemetry dropouts, and reentry breakup if unrecovered past critical lead time.",
        ],
    )


def interactive_orbit_scenario_check(start_utc: datetime, mt_tz: ZoneInfo) -> None:
    """Prompt for custom orbit/decay parameters and run a targeted what-if orbit check."""
    print("\n--- CUSTOM ORBIT DECAY / DEPARTURE CHECK (Press Enter for default) ---")

    init_alt_raw = prompt_float_optional("  Initial altitude (km, default 408.0): ")
    dv_raw = prompt_float_optional("  Impulse delta-v (km/s, e.g., -0.12; default -0.12): ")
    drag_raw = prompt_float_optional("  Base decay rate (km/min, default 0.08): ")
    reentry_raw = prompt_float_optional("  Reentry interface altitude (km, default 100.0): ")

    # Only run a separate custom printout if the user provided at least one override
    if all(v is None for v in (init_alt_raw, dv_raw, drag_raw, reentry_raw)):
        print("  Using baseline orbit scenario in main report.")
        return

    custom_res = simulate_orbit_decay(
        start_utc=start_utc,
        mt_tz=mt_tz,
        initial_alt_km=init_alt_raw if init_alt_raw is not None else 408.0,
        delta_v_km_s=dv_raw if dv_raw is not None else -0.12,
        drag_decay_km_per_min=drag_raw if drag_raw is not None else 0.08,
        reentry_alt_km=reentry_raw if reentry_raw is not None else 100.0,
        command_latency_min=2,
    )

    print(f"\n  [{custom_res.scenario_name} — Custom Parameters]")
    for line in custom_res.summary_lines:
        print(f"    {line}")


def main() -> None:
    mt_tz = ZoneInfo("America/Denver")
    start_utc = get_target_start_utc(mt_tz)
    command_latency_min = 2

    # 1. Evaluate any custom measurement values entered by the user
    interactive_measurement_check()

    # 2. Evaluate any custom orbit decay / delta-v parameters entered by the user
    interactive_orbit_scenario_check(start_utc=start_utc, mt_tz=mt_tz)

    # 3. Run baseline what-if catastrophe and safe-mode lead-time models
    thermal_res = simulate_thermal_runaway(
        start_utc=start_utc,
        mt_tz=mt_tz,
        command_latency_min=command_latency_min,
    )
    orbit_res = simulate_orbit_decay(
        start_utc=start_utc,
        mt_tz=mt_tz,
        command_latency_min=command_latency_min,
    )

    print("\n" + "=" * 86)
    print("WHAT-IF CATASTROPHIC ANOMALY & SAFE-MODE LEAD-TIME PREDICTOR (SIMPLIFIED MODEL)")
    print("=" * 86)
    for res in (thermal_res, orbit_res):
        print(f"\n[{res.scenario_name}]")
        for line in res.summary_lines:
            print(f"  {line}")
    print(
        "\nNote: Simplified analytical models for test/FDIR prototyping; "
        "actual spacecraft timelines depend on full 6-DOF dynamics, thermal mass, and ground contact."
    )
    print("=" * 86)


if __name__ == "__main__":
    main()