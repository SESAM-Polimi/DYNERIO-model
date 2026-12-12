# ENTICE T3.5 · T4.2 → CapStock → dynER

This application uses electricity generation from ENTICE Task 4.2 to estimate operating capacity, installations, retirements and materials for solar PV, onshore wind and offshore wind. T4.2 generation enters as the exogenous input `P` in GWh/year. T4.2 capacity and additions are references for post-processing.

The shared [CVXLab formulation](formulation/problem.yml) keeps each model's original region and time grid. It distinguishes missing observations from reported zeros and keeps overlapping aggregates separate. CapStock ages the installed cohorts and permits underutilisation where surviving stock and falling generation make the lower load bound infeasible. dynER applies the design mix and bill of materials of each installation cohort to gross additions, operating stock and retirements. [Data inventory and calibration assumptions](DATA_REQUIREMENTS.md)

## Local inputs and setup

Run these commands from `applications/entice/` with Python 3.13.

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Set `workspace` to an external local directory or use the existing ENTICE `cvxlab` data folder. The scripts default to the ignored `work/` folder for a new workspace. Set `runs` to the local Deliverable 4.2 `Runs` directory. The importer looks for the original six model exports inside it.

```bash
workspace="/path/to/local/entice/cvxlab"
runs="/path/to/T4.2/Runs"
python import_t42.py "$runs" --output "$workspace"
python prepare_case.py --workspace "$workspace" --list
```

The importer writes `scenarios.csv` and `<model>/input_data/` and `<model>/reference_data/` beneath the workspace. It supports **GEM-E3, ICES, NEMESIS-World, GEMINI-E3, ENVISAGE and FIDELIO**. Each export retains the original labels, reported values, units and sources. The branch contains the importer, CSV schemas, formulation and analysis tools. The input extracts, calibrated data, workbook, database and rendered dashboards live in the local workspace.

## Prepare and solve a case

Use `--list --model NEMESIS-World` to find the native names and identify the reference and policy cases. Set `reference_scenario` and `policy_scenario` to those exact labels.

```bash
reference_scenario="exact reference label"
policy_scenario="exact policy label"
model_data="$workspace/NEMESIS-World"

python prepare_case.py --workspace "$workspace" --model NEMESIS-World \
  --scenario "$reference_scenario" --output "$model_data/cases/reference"
python prepare_case.py --workspace "$workspace" --model NEMESIS-World \
  --scenario "$policy_scenario" --output "$model_data/cases/tariff_grp1"
```

`P.csv` holds the target generation. `generation_provenance.csv` records the source cells and any documented split shares. For models with aggregate solar or wind, supply `--shares` using [the generation shares schema](templates/generation_shares.csv) where native values are unavailable. The [data inventory](DATA_REQUIREMENTS.md#t42-generation-availability) records what each export can support.

For a calibrated solve, supply the five [calibration tables](templates/) in `$workspace/<model>/input_data/calibration/`, or pass their directory with `--calibration`. For the NEMESIS diagnostic, place these local files in `$workspace/NEMESIS-World/input_data/`:

| Local file | Source and format |
| --- | --- |
| `region_mapping_candidate.csv` | Candidate ISO3-to-NEMESIS mapping from ENTICE WP2/T3.2. [Schema](templates/region_mapping.csv) |
| `diagnostic/irena_capacity_2016_2025.csv` | IRENA country capacity by year and technology. [Schema](templates/irena_capacity_2016_2025.csv) |
| `irena_2021_2024_for_utilization.csv` | IRENA country generation and capacity for the aligned diagnostic. [Schema](templates/irena_2021_2024_for_utilization.csv) |

Build a common provisional opening fleet and solve the two diagnostics. The explicit opening bridge is a synthetic sensitivity based on shortfalls against the independent IRENA stock proxy. The installation vintages and material coefficients still require calibration for quantitative projections.

```bash
diagnostic="$model_data/input_data/diagnostic"
python NEMESIS-World/prepare_diagnostic.py --workspace "$workspace" \
  --case "$model_data/cases/reference" --case "$model_data/cases/tariff_grp1" \
  --diagnostic-opening-bridge --output "$diagnostic"

for name in reference tariff_grp1; do
  case_dir="$model_data/cases/$name"
  python run_case.py "$case_dir" --calibration "$diagnostic" --output "$case_dir/diagnostic"
  python compare_capacity.py "$case_dir/diagnostic" --workspace "$workspace" \
    --output "$case_dir/diagnostic/comparison"
done

python verify_t42.py --workspace "$workspace" --baseline "/path/to/T4.2 Baseline Electricity Generation.xlsx" \
  --output "$workspace/VERIFICATION.json"
```

The run exports CapStock stocks and flows in MW, vintages, realised utilisation, and the original and applied minimum load factors. dynER outputs use tonnes and preserve the effective material composition by cohort in kg/MW. Capacity additions and retirements are totals over the model interval.

## NEMESIS 2025 alignment

The aligned diagnostic anchors 2025 generation to IRENA-derived stock and independently estimated utilisation, then carries forward each scenario's absolute T4.2 changes. It keeps CGE capacity for comparison after the solve. The [data inventory](DATA_REQUIREMENTS.md#nemesis-2025-aligned-variant) explains the anchor and fallback for load factors.

```bash
python NEMESIS-World/prepare_aligned.py --workspace "$workspace" \
  --case "$model_data/cases/reference" --case "$model_data/cases/tariff_grp1"
for name in reference tariff_grp1; do
  case_dir="$model_data/cases/${name}_aligned_2025"
  python run_case.py "$case_dir" --calibration "$model_data/input_data/aligned_2025" --output "$case_dir/diagnostic"
  python compare_capacity.py "$case_dir/diagnostic" --workspace "$workspace" \
    --output "$case_dir/diagnostic/comparison"
done
```

## Comparisons

The [dashboard guide](dashboard/README.md) shows how to rebuild the historical electricity generation and capacity charts and the SQLite comparison across models and scenarios. Each dashboard embeds the data it displays, so generate it in the local workspace.
