# The following lines use SSL to secure the HTTPS (verify certificates), import time stamps,
# and uses a function to open URLs
import ssl
from datetime import datetime, timedelta, timezone
from urllib.request import urlopen
from zoneinfo import ZoneInfo

# The following lines supply certificate for python to verify HTTPS connections, then imports skyfield
# data to load the astronomical data and ground locations on Earth's ellipsoid model
import certifi
from skyfield.api import EarthSatellite, load, wgs84

# CelesTrak GP endpoint for ISS (NORAD ID 25544) in TLE format, stores the URL in text format
CELESTRAK_ISS_TLE_URL = (
    "https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=TLE"
)

# Ground station coordinates (Erie, CO)
LAT_DEG = 39.57
LON_DEG = -105.02
ELEVATION_M = 1600.0  # Approximate elevation in meters


# Pulls URL and returns tuple
def fetch_iss_tle(url: str = CELESTRAK_ISS_TLE_URL) -> tuple[str, str, str]:
    """Download and parse the 3-line TLE for the ISS from CelesTrak."""
    # Creates SSL to trust file path and prevent error
    ssl_context = ssl.create_default_context(cafile=certifi.where())
    # Opens URL with time-out clause of 15 seconds, decodes celestrak data
    with urlopen(url, timeout=15, context=ssl_context) as response:
        raw_text = response.read().decode("utf-8")

    # Splits response into distinct lines, trims whitespace and blank lines
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    # Following lines make sure output has at least three lines to later prevent index error
    if len(lines) < 3:
        raise ValueError(f"Unexpected TLE response from CelesTrak:\n{raw_text}")

    name, line1, line2 = lines[0], lines[1], lines[2]
    return name, line1, line2


# Prompts user for a start time in Mountain Time, or defaults to current time
def get_target_start_utc(mt_tz: ZoneInfo) -> datetime:
    """Prompt user for a start time in Mountain Time (YYYY-MM-DD HH:MM), or use now."""
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)

    while True:
        prompt = (
            "Enter start time in Mountain Time (YYYY-MM-DD HH:MM), "
            "or press Enter for current time: "
        )
        user_input = input(prompt).strip()

        if not user_input:
            return now_utc

        try:
            # Parse local time string, attach Mountain Time zone, and convert to UTC
            naive_dt = datetime.strptime(user_input, "%Y-%m-%d %H:%M")
            local_dt = naive_dt.replace(tzinfo=mt_tz)
            return local_dt.astimezone(timezone.utc)
        except ValueError:
            print("Invalid format. Use YYYY-MM-DD HH:MM (e.g., 2026-12-20 18:30).")


# Propagates ISS visibility over 1-minute intervals starting at start_utc
def propagate_iss_window(
    start_utc: datetime,
    num_minutes: int = 24 * 60,
) -> tuple[str, list[datetime], list[float], list[float], list[float]]:
    """Return satellite name, UTC timestamps, elevation (deg), azimuth (deg), and range (km)."""
    name, line1, line2 = fetch_iss_tle()

    # Convert UTC timestamps to Skyfield timescale and propagate ISS position with SGP4
    ts = load.timescale()
    satellite = EarthSatellite(line1, line2, name, ts)
    ground_station = wgs84.latlon(LAT_DEG, LON_DEG, elevation_m=ELEVATION_M)

    datetimes_utc = [start_utc + timedelta(minutes=m) for m in range(num_minutes + 1)]
    times = ts.from_datetimes(datetimes_utc)

    # Topocentric vector: satellite position minus ground station position
    difference = satellite - ground_station
    topocentric = difference.at(times)
    alt, az, distance = topocentric.altaz()

    return (
        name,
        datetimes_utc,
        list(alt.degrees),
        list(az.degrees),
        list(distance.km),
    )


def get_iss_visibility_mask(start_utc: datetime, num_minutes: int = 24 * 60) -> list[bool]:
    """Return a boolean list indicating whether ISS elevation > 0 deg at each 1-min step."""
    _, _, alt_deg_list, _, _ = propagate_iss_window(start_utc=start_utc, num_minutes=num_minutes)
    return [alt_deg > 0.0 for alt_deg in alt_deg_list]


# Above lines set up to pull data. The following lines are to execute the main function
def main() -> None:
    # Set Mountain Time zone and get start timestamp (either user-specified or current time)
    mt_tz = ZoneInfo("America/Denver")
    start_utc = get_target_start_utc(mt_tz)
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)

    # Warn if propagating more than 48 hours from now, as drag and reboosts cause drift
    days_offset = abs((start_utc - now_utc).total_seconds()) / 86400.0
    if days_offset > 2.0:
        print(
            f"Note: Start time is {days_offset:.1f} days from now; "
            "SGP4 accuracy degrades over multi-day windows due to drag and reboosts."
        )

    num_minutes = 24 * 60
    name, datetimes_utc, alt_deg_list, az_deg_list, dist_km_list = propagate_iss_window(
        start_utc=start_utc,
        num_minutes=num_minutes,
    )
    print(f"Loaded: {name}")

    start_mt = start_utc.astimezone(mt_tz)
    print(
        f"\nTimestamps where {name} is above horizon (alt > 0 deg) "
        f"at ({LAT_DEG}, {LON_DEG}) for 24h starting {start_mt.strftime('%Y-%m-%d %H:%M:%S %Z')}:\n"
    )

    # Filter to moments above the horizon, display in Mountain Time, and count intervals
    visible_count = 0
    for dt_utc, alt_deg, az_deg, dist_km in zip(
        datetimes_utc, alt_deg_list, az_deg_list, dist_km_list
    ):
        if alt_deg > 0.0:
            visible_count += 1
            dt_mt = dt_utc.astimezone(mt_tz)
            print(
                f"{dt_mt.strftime('%Y-%m-%d %H:%M:%S %Z')} | "
                f"El: {alt_deg:5.2f} deg | "
                f"Az: {az_deg:6.2f} deg | "
                f"Range: {dist_km:7.1f} km"
            )

    print(f"\nTotal 60-second intervals above horizon: {visible_count}")


# This prevents auto-running, only run when code is executed
if __name__ == "__main__":
    main()