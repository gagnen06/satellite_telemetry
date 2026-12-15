# Satellite Telemetry & Pass Verification Pipeline

A modular Python prototype demonstrating systems integration, verification, and test (IV&T) workflows for spacecraft telemetry, ground-station pass visibility, and off-nominal / FDIR consequence modeling.

## Modules

* **`main.py`** — Fetches live ISS TLE data (NORAD ID 25544) from CelesTrak, propagates visibility over a 24-hour window in 1-minute steps from Erie, CO (`39.57° N, -105.02° E`, `1600 m`), converts between UTC and Mountain Time (`America/Denver`), and produces a boolean pass visibility mask.
* **`telemetry_generator.py`** — Generates deterministic (`seed=42`) 1-minute spacecraft telemetry (`bus_voltage_v`, `solar_current_a`, `battery_temp_c`, `pointing_error_deg`) aligned with real pass windows and a simplified ~92-minute LEO sunlight/eclipse cycle, injects ground-truth anomalies, and writes `data/simulated_telemetry.csv`.
* **`verify_telemetry.py`** — Evaluates telemetry channels against `WARNING` and `CRITICAL` bounds, tracks detection of injected faults alongside unintended threshold crossings, and writes `data/telemetry_discrepancies.csv`.
* **`summary.py`** — Runs orbital propagation, telemetry generation, and limit verification end-to-end and outputs a consolidated final summary (`data/verification_summary.txt`).
* **`plot_telemetry.py`** — Plots all four telemetry channels over the 24-hour window with shaded ISS pass windows, threshold lines, and circled discrepancies (`data/telemetry_overview.png`).
* **`what_if_predictor.py`** — Evaluates custom telemetry readings against channel limits, supports custom orbital decay / delta-v inputs, models simplified thermal runaway and altitude decay trajectories, and estimates the latest safe-mode trigger minute given command latency.

## Setup & Execution

1. Clone the repository:
   ```bash
   git clone https://github.com/gagnen06/satellite_telemetry.git
   cd satellite_telemetry
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the simulation pipeline:
   ```bash
   python main.py
   ```
