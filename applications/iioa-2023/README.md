# IIOA 2023 · Global energy transition

This CVXLab implementation reproduces the global DYNERIO application presented at the 29th International Input–Output Association Conference in Alghero. The case covers two energy scenarios (minimum cost and minimum emissions), three price sensitivities, and 15 biennial periods from 2022 through 2050. [Conference abstract](https://www.iioa.org/conferences/29th/papers/files/4714.pdf)

```mermaid
flowchart LR
    ESM["Energy-system exports"] -->|"Operating capacity"| MRIO["MRIO: supply–use balance"]
    MRIO --> DYN["dynER: material flows"]
    ESM -->|"Retirements"| DYN
```

The energy-system exports supply operating capacity and retirements. The MRIO and dynER stages solve sequentially in CVXLab with HiGHS. The supply–use system has four MRIO regions (China, Europe, United States and rest of world). Recycling retains the eight regions of the energy-system exports.

## Run the case

From this directory, use Python 3.13.

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
python verify.py
```

To select one scenario, use `--scenario FLS` (Min cost) or `--scenario BLS` (Min emissions). The names `"Min cost"` and `"Min emissions"` also work. Both scenarios run by default. Use `--output DIRECTORY` on the runner and `--results DIRECTORY` on the validator to choose a different results directory.

| Output in `results/` | Contents |
| --- | --- |
| `database.db` | CVXLab results and lookup tables for scenarios, regions, products and activities. |
| `production_eur_billion.csv` | Gross output by MRIO region, activity or commodity, and scenario, year and sensitivity. |
| `material_use_kt.csv` | Copper, lithium, nickel, silicon, neodymium and dysprosium use in kt, by supplier region and consuming region and activity. Summing by supplier gives extraction and summing by consumer gives demand. |
| `recycling.csv` | End-of-life quantities by energy-model region, technology, material, scenario, year and price sensitivity, with both period and cumulative values in the original script's convention. |

The historical recycling script applies technology prices in EUR/W for power and EUR/battery for batteries directly to the retirement series. The port retains that convention in the `recovered_legacy` and `cumulative_legacy` columns for comparison with the archived results. The material-use table has an explicit physical unit in kt.

## Calculation and verification

1. [Preparation](prepare.py) rebuilds the technical coefficients from the original supply–use tables and technology workbooks. It factors the Leontief system once to calculate the response to the background demand and each localized capacity shock.
2. [CVXLab](model/problem.yml) applies those responses to the capacity-linked demand of each case. dynER uses the resulting production, the supplier’s material prices and the fixed 2022 recycling recipes to compute material use and recovered quantities. As in the original study, battery retirements are allocated 40% to LFP and 30% each to NCA and NMC.
3. [Verification](verify.py) compares 3,240 values against the published global extraction and average regional and technology plots. If you have the archived `materials_recycling.xlsx`, pass `--recycling-reference PATH` to verify another 4,320 period values.

The original [inputs](Data/), [plots](Plots/), [Python entry point](Main.py), [scripts](Code/) and [paths workbook](paths.xlsx) accompany the port for provenance. The CVXLab runner locates its inputs relative to this directory.

## Citation

Rinaldi, L., Rocco, M. V., & Colombo, E. (2023). An integrated energy-economic model for the energy transition: insights on critical raw materials exploitation. 29th International Input–Output Association Conference, Alghero, Italy. [Conference abstract](https://www.iioa.org/conferences/29th/papers/files/4714.pdf)
