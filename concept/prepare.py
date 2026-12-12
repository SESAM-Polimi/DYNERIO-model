"""Build temporary CVXLab inputs directly from the published supplement."""

import csv
from itertools import product

import numpy as np
from openpyxl import Workbook
from scipy.stats import weibull_min

from supplementary import (
    AGES, CAP_PERIODS, FLOW_PERIODS, MATERIALS, MRIO_PERIODS, POWER,
    PREVIOUS_PERIODS, REGIONS, SECTORS,
)


def mrio_inputs(book):
    baseline_flows = book.block("MRIO_y=0", "E8:L15", blanks_as_zero=True)
    baseline_demand = book.block("MRIO_y=0", "N8:O15", blanks_as_zero=True)
    baseline_output = baseline_flows.sum(axis=1) + baseline_demand.sum(axis=1)
    demand_total = baseline_demand.sum(axis=0)
    baseline_coefficients = baseline_flows / baseline_output
    demand_shares = baseline_demand / demand_total
    value_added = book.block("MRIO_y=0", "E18:L18", blanks_as_zero=True).ravel() / baseline_output
    production_emissions = book.block("MRIO_y=0", "E21:L21", blanks_as_zero=True).ravel() / baseline_output

    def consumption_by_region(demand):
        return demand.reshape(len(REGIONS), len(SECTORS), len(REGIONS)).sum(axis=0).T.ravel()

    consumption_emissions = (
        book.block("MRIO_y=0", "S8:S15", blanks_as_zero=True).ravel()
        / consumption_by_region(baseline_demand)
    )
    growth = book.block("MRIO", "D12:D13").ravel()
    switch_step = book.block("MRIO", "D22:D23").ravel()
    efficiency = book.block("MRIO", "E22:E23").ravel()
    renewables = np.vstack([book.block("MRIO", cells).ravel() for cells in ("F17:W17", "F19:W19")])
    coefficients, demands, emissions = [], [], []
    for period in MRIO_PERIODS:
        a = baseline_coefficients.copy()
        shares = demand_shares.copy()
        if period:
            for region in range(len(REGIONS)):
                fuel = region * len(SECTORS) + SECTORS.index("P.2")
                electricity = slice(fuel + 1, fuel + 3)
                switch = min(1.0, period * switch_step[region])
                share = renewables[region, period]
                for matrix, baseline in ((a, baseline_coefficients), (shares, demand_shares)):
                    matrix[fuel] = baseline[fuel] * (1 - switch)
                    total = baseline[electricity].sum(axis=0) + baseline[fuel] * switch / efficiency[region]
                    matrix[electricity] = np.stack((total * (1 - share), total * share))
        demand = shares * ((1 + period * growth) * demand_total)
        coefficients.append(a)
        demands.append(demand)
        emissions.append(consumption_emissions * consumption_by_region(demand))
    return {
        "A": (("region", "sector", "region_to", "sector_to", "period"), np.stack(coefficients, axis=-1)),
        "Y": (("region", "sector", "region_to", "period"), np.stack(demands, axis=-1)),
        "EY_input": (("region", "sector", "period"), np.stack(emissions, axis=-1)),
        "w_coeff": (("region", "sector"), value_added),
        "eZ_coeff": (("region", "sector"), production_emissions),
        "X": (("region", "sector", "period"), np.zeros_like(emissions).T),
    }


def capstock_inputs(book):
    availability = book.block("CapStock", "F21:G24")
    lifetimes = book.block("CapStock", "F27:G28")
    shapes = book.block("CapStock", "C5:C6").ravel()
    costs = book.block("CapStock", "F31:G32")
    age_offsets = book.block("CapStock", "F35:F36").ravel()
    ages = np.arange(1, len(CAP_PERIODS) + 1)
    lags = np.subtract.outer(CAP_PERIODS, CAP_PERIODS)
    age_at_step = ages + age_offsets[:, None]
    fractions = weibull_min.pdf(ages, shapes[:, None], scale=lifetimes[:, 0, None])
    retirement_new = np.where(lags >= 0, np.round(fractions, 3)[:, np.maximum(lags, 0)], 0)
    retirement_initial = np.round(
        weibull_min.pdf(age_at_step, shapes[:, None], scale=lifetimes[:, 0, None]), 1
    )

    discount = (1 + book.scalar("CapStock", "C3")) ** -np.asarray(CAP_PERIODS)
    discount[-1] = 0  # The supplementary objective excludes the terminal period.
    installation = (("region", "sector", "period"), np.zeros((len(REGIONS), len(POWER), len(CAP_PERIODS))))
    scalar = ("region", "sector", "scalar")
    return {
        "K_new": installation,
        "K_dis": installation,
        "av_min": (scalar, availability[:, 0]),
        "av_max": (scalar, availability[:, 1]),
        "lifetime": (scalar, np.tile(lifetimes[:, 0], len(REGIONS))),
        "economic_life": (scalar, np.tile(lifetimes[:, 1], len(REGIONS))),
        "shape": (scalar, np.tile(shapes, len(REGIONS))),
        "c_var": (scalar, np.tile(costs[0], len(REGIONS))),
        "c_inv": (scalar, np.tile(costs[1], len(REGIONS))),
        "native_retirement": (("scalar",), [0]),
        "interest": (("period",), np.full(len(CAP_PERIODS), book.scalar("CapStock", "C4"))),
        "discount": (("period",), discount),
        "stock_accumulation": (("period", "period_to"), (lags >= 0) & (np.asarray(CAP_PERIODS) > 0)),
        "age_selection": (("sector", "period", "age"), age_at_step[:, :, None] == AGES),
        "retirement_excel_new": (("sector", "period", "period_to"), retirement_new),
        "retirement_excel_initial": (("sector", "period"), retirement_initial),
    }


def dyner_inputs(book):
    shares = book.block("dynER", "D12:E15").reshape(len(POWER), len(REGIONS), len(REGIONS))
    trade = np.zeros((len(REGIONS), len(POWER), len(REGIONS), len(POWER)))
    for technology, share in enumerate(shares):
        trade[:, technology, :, technology] = share
    material_content = book.block("dynER", "D19:D22").reshape(len(MATERIALS), len(POWER))
    identity = np.eye(len(MATERIALS))
    return {
        "TS": (("region", "sector", "region_to", "sector_to"), trade),
        "MC": (("region", "material", "region_to", "sector_to"), np.kron(np.eye(len(REGIONS)), material_content)),
        "MR": (("region", "material", "period"), book.block("dynER", "F26:P29")),
        "ME": (("region", "material", "material_to"), book.block("dynER", "D33:E34")[:, :, None] * identity),
        "global_aggregation": (("material", "region_to", "material_to"), np.tile(identity, (1, len(REGIONS)))),
        "manufacturing_mask": (
            ("region", "sector", "period"),
            np.repeat((trade.sum(axis=(2, 3)) > 0)[..., None], len(PREVIOUS_PERIODS), axis=-1),
        ),
    }


def write_sets(path):
    workbook = Workbook()
    workbook.remove(workbook.active)

    def add(name, headers, rows):
        sheet = workbook.create_sheet(f"_set_{name.upper()}")
        sheet.append([f"{name}_Name", *(f"{name}_{label}" for label in headers)])
        for row in rows:
            sheet.append(row)

    for name, labels in (("region", REGIONS), ("material", MATERIALS), ("age", AGES), ("scalar", ("value",))):
        add(name, (), ((label,) for label in labels))
    add("sector", ("power",), ((sector, "yes" if sector in POWER else "no") for sector in SECTORS))
    period_flags = (CAP_PERIODS, FLOW_PERIODS, PREVIOUS_PERIODS, (0,))
    add("period", ("cap", "flow", "previous", "initial"), (
        (period, *("yes" if period in subset else "no" for subset in period_flags))
        for period in MRIO_PERIODS
    ))
    workbook.save(path)


def write_inputs(book, directory):
    base_axes = {
        "region": REGIONS, "region_to": REGIONS, "sector": POWER, "sector_to": POWER,
        "period": CAP_PERIODS, "period_to": CAP_PERIODS, "scalar": ("value",),
        "age": AGES, "material": MATERIALS, "material_to": MATERIALS,
    }
    groups = (
        (mrio_inputs(book), base_axes | {"sector": SECTORS, "sector_to": SECTORS, "period": MRIO_PERIODS}),
        (capstock_inputs(book), base_axes),
        (dyner_inputs(book), base_axes | {"period": FLOW_PERIODS}),
    )
    for tables, axes in groups:
        for name, (dimensions, values) in tables.items():
            coordinates = product(*(
                PREVIOUS_PERIODS if name == "manufacturing_mask" and dim == "period" else axes[dim]
                for dim in dimensions
            ))
            with (directory / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                writer.writerow([*(f"{dim}_Name" for dim in dimensions), "values"])
                writer.writerows(
                    (*key, value)
                    for key, value in zip(coordinates, np.asarray(values, dtype=float).ravel(), strict=True)
                )
