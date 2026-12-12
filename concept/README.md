# DYNERIO concept

**A reproducible CVXLab implementation of the DYNERIO paper’s supplementary example.**

DYNERIO (Dynamic Extraction and Recycling Input–Output) connects changes in final demand to the electricity capacity needed to meet that demand and the materials needed to build it. This example covers **two regions** (OECD and rest of world), **two electricity technologies** and **two materials** (neodymium and silicon). [Paper and supplementary materials](https://doi.org/10.1016/j.resconrec.2023.106900)

[Run the example](#run-the-example) · [Verify the results](#verify-the-results) · [Cite this work](#cite-this-work) · [License](#license)

## Model workflow

```mermaid
flowchart LR
    MRIO["MRIO<br/>Electricity demand"] --> CAP["CapStock<br/>Capacity planning"]
    CAP --> DYN["dynER<br/>Material flows"]
```

| Module | What it computes | Example outputs |
| --- | --- | --- |
| **MRIO** | Translates final demand for goods and services into electricity requirements. | Sector output and electricity demand |
| **CapStock** | Finds the least-cost electricity capacity plan that meets demand. | Operating capacity, new installations, retirements and costs |
| **dynER** | Tracks the material flows associated with capacity additions and retirements. | Gross material demand, recycling, net demand and extraction |

## Run the example

Use **Python 3.13** and download the Excel workbook from the article's **Supplementary materials** section. Save it anywhere on your machine, for example as `supplement.xlsx` in this directory. [Article and supplementary materials](https://doi.org/10.1016/j.resconrec.2023.106900) · [Download the supplementary workbook from Elsevier](https://ars.els-cdn.com/content/image/1-s2.0-S092134492300037X-mmc1.xlsx)

From the repository root, run:

```bash
cd concept
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py --supplement supplement.xlsx
python verify.py --supplement supplement.xlsx
```

The runner reads the workbook locally, generates the CVXLab inputs in a temporary directory, and writes `results/database.db`. It reads the saved cell values without opening Excel. The model runs with [CVXLab 1.1.0](https://pypi.org/project/cvxlab/1.1.0/) and [HiGHS](https://highs.dev/) by default.

To use a workbook saved elsewhere or to choose a different results directory, pass the desired paths:

```bash
python run.py --supplement "/path/to/supplement.xlsx" --output results/reproduction
python verify.py --supplement "/path/to/supplement.xlsx" --database results/reproduction/database.db
```

## Verify the results

`verify.py` compares **2,306 values across 18 output tables** and the CapStock objective directly with the supplied workbook. The checks include all published periods (MRIO 0–17, CapStock 0–11 and dynER 1–11). The workbook provides the baseline and exogenous assumptions to the runner. Its saved future results are read by the verifier.

<details>
<summary>Retirement curves and the final-period solution</summary>

The model preserves the retirement-curve rounding in the supplementary workbook. More than one final-period capacity plan achieves the same CapStock objective. Primal simplex with presolve disabled reproduces the final-period solution recorded in Excel. The runner also supports `--solver GUROBI` with a separate Gurobi installation and license.

</details>

## Repository layout

| Path | Contents |
| --- | --- |
| [`cvxlab_model/`](cvxlab_model/) | CVXLab equations and variable definitions in YAML. |
| [`prepare.py`](prepare.py) | Builds the model sets and inputs from the supplement. |
| [`run.py`](run.py) | Runs MRIO, CapStock and dynER and saves the results to SQLite. |
| [`verify.py`](verify.py) | Compares the database directly with the supplementary workbook. |

## Cite this work

Rinaldi, L., Rocco, M. V., & Colombo, E. (2023). Assessing critical materials demand in global energy transition scenarios based on the Dynamic Extraction and Recycling Input-Output framework (DYNERIO). *Resources, Conservation & Recycling*, 191, 106900. [Article and supplementary materials](https://doi.org/10.1016/j.resconrec.2023.106900)

The article’s machine-readable citation is in [`CITATION.cff`](CITATION.cff).

## License

The [MIT License](LICENSE) covers the Python source and repository documentation. The publisher hosts the supplementary workbook under its own terms. Keep the downloaded workbook and the generated results in your local working copy.
