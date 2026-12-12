"""Check IIOA results against the historical Plotly figures and optional recycling workbook."""

from argparse import ArgumentParser
import json
from pathlib import Path

import numpy as np
import pandas as pd

from prepare import MATERIALS, SCENARIOS, SENSITIVITIES


ROOT = Path(__file__).resolve().parent


def read_figure(path):
    html = path.read_text(encoding="utf-8")
    payload = html[html.rfind("Plotly.newPlot("):].split(",", 1)[1].lstrip()
    decoder = json.JSONDecoder()
    traces, end = decoder.raw_decode(payload)
    layout, _ = decoder.raw_decode(payload[end:].lstrip()[1:].lstrip())
    return traces, layout


def axis_number(trace):
    return int(trace.get("xaxis", "x")[1:] or "1") - 1


def compare(actual, expected, label):
    values = np.asarray(expected, dtype=float)
    found = np.asarray(actual, dtype=float)
    if found.shape != values.shape:
        raise ValueError(f"{label}: found {len(found)} values, expected {len(values)}")
    if not np.allclose(found, values, rtol=2e-8, atol=1e-8):
        worst = np.argmax(np.abs(found - values))
        raise ValueError(f"{label}: expected {values[worst]}, found {found[worst]} (value {worst + 1})")
    return len(values)


def verify(results, figures, recycling_reference):
    use = pd.read_csv(results / "material_use_kt.csv")
    scenarios = use["scenario_name"].unique().tolist()
    count = 0

    totals = use.groupby(["scenario_name", "material", "sensitivity", "year"])["use_kt"].sum()
    sensitivity_labels = dict(zip(("Avg", "Upper", "Lower"), SENSITIVITIES, strict=True))
    for scenario in scenarios:
        traces, layout = read_figure(figures / f"Total extraction ({scenario}).html")
        by_material = [note["text"] for note in layout["annotations"]]
        for trace in traces:
            material = by_material[axis_number(trace)]
            sensitivity = sensitivity_labels[trace["name"]]
            computed = totals.loc[scenario, material, sensitivity].loc[trace["x"]]
            count += compare(computed * 1e3, trace["y"], f"{scenario} / {material} / {sensitivity}")

    averages = use.loc[use["sensitivity"] == "Avg"].copy()
    technology_groups = {"PV plants", "Onshore wind plants", "Offshore wind plants",
                         "LFP batteries", "NCA batteries", "NMC batteries"}
    averages["activity"] = averages["activity"].where(averages["activity"].isin(technology_groups), "Other")
    for dimension, title in [
        ("origin", "extraction by region"),
        ("destination", "demand by region"),
        ("activity", "demand by technology"),
    ]:
        grouped = averages.groupby(["scenario_name", "material", dimension, "year"])["use_kt"].sum()
        for material in MATERIALS:
            path = figures / f"{material} {title} (Avg).html"
            if not path.exists():
                continue
            traces, layout = read_figure(path)
            names = [note["text"] for note in sorted(layout["annotations"], key=lambda note: note["x"])]
            for trace in traces:
                scenario = names[axis_number(trace)]
                if scenario not in scenarios:
                    continue
                section = trace["name"]
                computed = grouped.loc[scenario, material, section].loc[trace["x"]]
                count += compare(computed, trace["y"], f"{scenario} / {material} / {title} / {section}")

    print(f"Matched {count} published global, regional and technology material-flow values.")
    if recycling_reference is not None:
        recycling = pd.read_csv(results / "recycling.csv")
        keys = ["scenario_name", "esm_region", "sensitivity", "material", "year"]
        actual = recycling.groupby(keys)["recovered_legacy"].sum().sort_index()
        expected = pd.read_excel(recycling_reference).rename(columns=dict(zip(
            ["scenarios", "regions", "sensitivities", "materials", "years"], keys, strict=True
        )))
        expected = expected[expected["scenario_name"].isin(scenarios)].set_index(keys)["value"].sort_index()
        if not actual.index.equals(expected.index):
            raise ValueError("The archived recycling worksheet has a different coordinate grid.")
        recycle_count = compare(actual, expected, "Archived period recycling")
        print(f"Matched {recycle_count} values in the archived recycling workbook.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    parser.add_argument("--figures", type=Path, default=ROOT / "Plots" / "mrio")
    parser.add_argument("--recycling-reference", type=Path)
    args = parser.parse_args()
    verify(args.results, args.figures, args.recycling_reference)
