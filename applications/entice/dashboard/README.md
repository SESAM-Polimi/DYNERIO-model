# ENTICE electricity comparison

Build and open the local `index.html`. The dashboard compares the historical period 2016–2025 with the points exported under the common T4.2 Reference scenario. Both charts share a country or comparison-area filter and a technology filter. The plots use the actual years reported in the workbook. Use **View plotted values** to inspect the numbers.

The dashboard is a standalone HTML snapshot generated from the local `T3.5 Electricity Generation.xlsx` workbook. Electricity generation uses the historical sources in the generation sheet. Installed capacity uses the IRENA year-end data in the capacity sheet. This sheet includes the detailed NEMESIS-World capacity series and the GEM-E3 aggregate wind export for the 18 reported regions. It uses GW throughout and preserves the export names, native years, recorded zeros and source details. Regional historical sums use the country lists in the T4.2 scenario protocol. The capacity series are retained for ex-post checks.

Run from `applications/entice/`. Set `workspace` to the local directory described in the [application README](../README.md).

```bash
python dashboard/build_historical.py \
  --workbook "$workspace/T3.5 Electricity Generation.xlsx" \
  --output "$workspace/dashboard/index.html"
```

## Cross-model and cross-scenario dashboard

Open `$workspace/dashboard/legacy-index.html` in a browser. The dashboard is a standalone snapshot generated from `entice_t35.db`. It covers CGE electricity generation, `P`, operating capacity, realised load factors, installations and retirements, and materials in use, in new installations and at end of life.

- **Across models.** Select a common T4.2 scenario and compare two models or all of them. The default chart shows total electricity generation in the reference scenario. The [scenario crosswalk](../templates/scenario_crosswalk.csv) links the original labels to the common protocol cases. These cover the reference and the five coalition configurations with tariffs, or tariffs and subsidies. The crosswalk uses run labels, codes or metadata and Table 2 and §1.6.2 of the protocol. Implementation can vary by model.
- **Across scenarios.** Select one model and two of its original scenarios. NEMESIS-World opens with the reference and `Tariff_grp1`. Dashed lines in the operating-capacity chart show CGE capacity as an ex-post reference. Under **DYNERIO variant**, **2025 aligned** uses the independent IRENA opening and regional load factors. **Original T4.2 P** shows the earlier diagnostic. The CGE references are available for both.

## Compare regions

Across scenarios, select native regions and any aggregates with data for the chosen series. Across models, select countries and T4.2 blocs that match at least two of the selected models. For example, EU-27 uses `DE + ES + FR + IT + OE` in NEMESIS and `DEU + FRA + ITA + XEU` in ENVISAGE. **Original scenarios and source regions** lists the regions used for each series.

The [geographic crosswalk](../templates/geography_crosswalk.csv) follows the regional documentation and the aggregations used in WP4 comparisons. WP4 geographic proxies are off by default. For example, GEM-E3 `EU28` can be included as an EU-27 proxy. The legend and the source-region table identify selected proxies. The dashboard uses whole native regions and only sums them when all members have a value for that year.

For **CapStock realised load factor**, the native total and comparison areas divide total generation by total operating capacity times 8,760 hours. Cells with zero capacity have no individual realised value.

## SQLite database

| Table or view | Contents |
|---|---|
| `cases`, `case_years`, `case_regions` | Six models, original scenarios, years and step lengths, native regions and aggregates |
| `scenario_families`, `case_scenario_families` | Common T4.2 scenarios and their original labels by model |
| `comparison_areas`, `comparison_area_members`, `comparison_area_points` | Countries and T4.2 blocs, member regions, match quality and series coverage |
| `cge_observations` | T4.2 electricity extracts for T3.5, including historical data, missing values and reported zeros. Original variable, unit, value, file, sheet and row are retained. |
| `prepared_cases`, `prepared_generation` | Prepared `P` grids in GWh/year with source provenance |
| `dynerio_runs`, `capstock`, `capstock_cohorts` | Diagnostic capacity stocks and flows in MW by region, technology, period and cohort |
| `material_flows`, `effective_bom` | dynER results in tonnes and applied material intensities in kg/MW |
| `calibrations`, `calibration_*`, `region_mapping_candidates` | Initial stock, lifetimes, load factors, technology mix, bills of materials, IRENA extract and candidate geographic mapping |
| `calibration_utilization_basis`, `irena_utilization_observations` | Historical country generation and capacity, regional load-factor estimates, coverage and fallback reasons |
| `opening_diagnostics` | Consistency between the IRENA stock, initial generation and assumed load factors |
| `capacity_comparison` | Ex-post comparison by scenario, region, technology and year. The difference is DYNERIO operating capacity minus CGE capacity. |
| `import_files` | Relative path and SHA-256 digest of each imported file |

The database covers the **T4.2 electricity extracts for T3.5**. The catalogue includes FIDELIO and its scenarios, with an empty electricity extract. Harmonised units are GWh/year for generation, MW for stocks and MW/year for CGE capacity additions. CapStock installations and retirements are MW per model interval. The dashboard uses separate indicators for these two flow units. `Solar`, `Solar|PV`, `Wind` and wind subcategories are distinct series.

The native total sums all native regions when coverage is complete. A model's reported `World` aggregate is a separate selection. Charts use T4.2 model years from 2025 onward. Historical observations remain available in the database.

## Refresh the dashboard

Supply the local `scenario_crosswalk.csv` and `geography_crosswalk.csv` under `$workspace/dashboard/`. Run this command from `applications/entice/` after updating the extracts or the cases in the workspace.

```bash
python build_dashboard.py --workspace "$workspace"
```

The script rebuilds the database and snapshot. It imports results from any case subdirectory containing `run.json`. The T4.2 and DYNERIO tables retain their source files. The database can be queried with SQLite.
