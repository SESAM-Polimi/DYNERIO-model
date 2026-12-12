"""Read the published IIOA workbooks and construct the CVXLab inputs."""

from itertools import product

import numpy as np
import pandas as pd
from openpyxl import load_workbook
from scipy import sparse
from scipy.sparse.linalg import splu


SCENARIOS = {"FLS": "Min cost", "BLS": "Min emissions"}
YEARS = tuple(range(2022, 2051, 2))
SENSITIVITIES = ("Avg", "Max", "Min")
MATERIALS = ("Copper", "Lithium", "Nickel", "Silicon", "Neodymium", "Dysprosium")
TECHNOLOGIES = (
    ("t.elect_pv", "PV power", "Photovoltaic plants", "PV plants", 1e12, 1.0),
    ("t.elect_wind", "Wind power", "Wind plants", "Wind plants", 1e12, 1.0),
    ("t.bev", "LFP batteries", "LFP batteries", "LFP batteries", 3e5, 0.4),
    ("t.bev", "NCA batteries", "NCA batteries", "NCA batteries", 3e5, 0.3),
    ("t.bev", "NMC batteries", "NMC batteries", "NMC batteries", 3e5, 0.3),
)
EUR_PER_BILLION = 1e9


def read_network(data):
    flows = data / "mrio/database/baseline/flows"
    transactions = pd.read_csv(flows / "Z.txt", index_col=[0, 1, 2], header=[0, 1, 2])
    demand = pd.read_csv(flows / "Y.txt", index_col=[0, 1, 2], header=[0, 1, 2])
    transactions = transactions.reindex(index=demand.index, columns=demand.index)
    if not np.isfinite(transactions.to_numpy()).all() or not np.isfinite(demand.to_numpy()).all():
        raise ValueError("The baseline supply–use tables contain missing or nonfinite flows.")
    output = transactions.sum(axis=1) + demand.sum(axis=1)
    coefficients = transactions.div(output.where(output != 0), axis=1).fillna(0)

    regions = sorted(demand.index.get_level_values(0).unique())
    added = set()
    updates = []
    sectors = data / "mrio/add sectors"
    for filename, sheets in [
        ("new_commodities.xlsx", ("input_to", "output_from")),
        ("new_activities.xlsx", ("input_from", "output_from")),
    ]:
        workbook = load_workbook(sectors / filename, read_only=True, data_only=True)
        try:
            for row in workbook["Final consumption"].iter_rows(min_row=4, values_only=True):
                if all(row[:3]):
                    added.update((region, row[1], row[2]) for region in regions)
                if any(value for value in row[3:] if isinstance(value, (int, float))):
                    raise ValueError(f"{filename} contains unexpected nonzero final demand.")
            for sheet in sheets:
                rows = list(workbook[sheet].values)
                columns = list(zip(*rows[:3]))
                updates.extend(
                    (tuple(row[:3]), columns[index], value)
                    for row in rows[3:]
                    for index, value in enumerate(row[3:], 3)
                    if isinstance(value, (int, float)) and value != 0
                )
        finally:
            workbook.close()

    nodes = pd.MultiIndex.from_tuples(sorted(set(demand.index) | added))
    network = coefficients.reindex(index=nodes, columns=nodes, fill_value=0)
    for row, col, value in updates:
        if row not in nodes or col not in nodes:
            raise ValueError(f"Unknown supply chain coordinate {row} → {col}")
        network.at[row, col] = value

    aggregation = pd.read_excel(data / "mrio/aggregations/baseline.xlsx", sheet_name=None, index_col=0)
    maps = {level: aggregation[level]["Aggregation"].dropna().to_dict() for level in ("Activity", "Commodity")}
    groups = [(region, level, maps[level].get(item, item)) for region, level, item in nodes]
    return nodes, regions, groups, network.to_numpy(), demand.reindex(nodes, fill_value=0)


def read_capacity(data, table, scenarios):
    mapping = pd.read_excel(data / "esm/map_set.xlsx", sheet_name="regions", index_col="ID")["NAME"]
    capacity = pd.read_csv(
        data / f"esm/data/{table}.csv",
        header=0,
        names=["scenario", "esm_region", "technology_id", "year", "value"],
    )
    selected = capacity[
        capacity["scenario"].isin(scenarios)
        & capacity["year"].isin(YEARS)
        & capacity["technology_id"].isin({technology[0] for technology in TECHNOLOGIES})
    ].copy()
    selected["esm_region"] = selected["esm_region"].map(mapping)
    result = selected.set_index(["scenario", "esm_region", "technology_id", "year"])["value"]
    expected = pd.MultiIndex.from_product(
        [scenarios, mapping.tolist(), sorted({tech[0] for tech in TECHNOLOGIES}), YEARS],
        names=result.index.names,
    )
    result = result.reindex(expected)
    if result.isna().any() or not np.isfinite(result.to_numpy()).all():
        raise ValueError(f"Missing, unknown or invalid records in {table} for the published case.")
    return result


def code_frame(records, columns, dimension, prefix):
    frame = pd.DataFrame(records, columns=columns)
    frame.index = pd.Index([f"{prefix}{n:05d}" for n in range(len(frame))], name=f"{dimension}_Name")
    return frame


def write_input(path, table, values, rows, cases):
    grid = pd.MultiIndex.from_product([rows.index, cases.index])
    pd.Series(values.ravel(), index=grid, name="values").to_csv(path / f"{table}.csv")


def prepare(data, model, scenarios):
    nodes, regions, groups, network, base_demand = read_network(data)
    node_keys = dict(zip(nodes, range(len(nodes)), strict=True))
    cases = code_frame(product(scenarios, SENSITIVITIES, YEARS),
                       ["scenario", "sensitivity", "year"], "case", "c")
    case_keys = list(cases.itertuples(index=False, name=None))
    cases["scenario_name"] = cases["scenario"].map(SCENARIOS)
    shock_records = [(region, tech[1]) for region, tech in product(regions, TECHNOLOGIES)]
    shocks = code_frame(shock_records, ["region", "technology"], "shock", "s")
    node_meta = code_frame(nodes.tolist(), ["region", "level", "item"], "node", "n")

    operating = read_capacity(data, "cap_o", scenarios)
    retired = read_capacity(data, "cap_d", scenarios)
    operating = operating.rename(index={
        region: "Rest of the World" for region in operating.index.levels[1] if region not in regions
    }, level="esm_region").groupby(level=[0, 1, 2, 3]).sum()
    technology_prices = pd.read_excel(data / "link/prices.xlsx", sheet_name="technologies",
                                     index_col=[0, 1], header=[0, 1])
    technology_prices.columns = technology_prices.columns.get_level_values(0)
    material_prices = pd.read_excel(data / "link/prices.xlsx", sheet_name="materials", index_col=[0, 1])
    if (material_prices.loc[:, list(MATERIALS)] <= 0).any().any():
        raise ValueError("Material prices must be positive.")

    # Remove the regional demand cells overwritten by the historical capacity shock.
    # Solve once for the background and for one EUR of each localized shock.
    demand_basis = np.zeros((len(nodes), len(shocks) + 1))
    shock_values = np.ones((len(shocks) + 1, len(cases)))
    for i, (region, tech) in enumerate(product(regions, TECHNOLOGIES), 1):
        technology_id, price_key, commodity, _, conversion, _ = tech
        row = region, "Commodity", commodity
        demand_basis[node_keys[row], i] = 1
        base_demand.at[row, (region, "Consumption category", "Final demand")] = 0
        shock_values[i] = [
            operating.loc[scenario, region, technology_id, year]
            * technology_prices.at[(region, sensitivity), price_key]
            * conversion / EUR_PER_BILLION
            for scenario, sensitivity, year in case_keys
        ]
    demand_basis[:, 0] = base_demand.sum(axis=1).to_numpy() / EUR_PER_BILLION
    response = splu(sparse.eye(len(nodes), format="csc") - sparse.csc_matrix(network)).solve(demand_basis)
    shocks.loc["s_background", ["region", "technology"]] = ("", "Background final demand")
    # Keep lexical coordinate order consistent in the templates and SQLite.
    response = np.column_stack((response[:, 1:], response[:, 0]))
    shock_values = np.concatenate((shock_values[1:], shock_values[:1]), axis=0)

    grouped = {key: np.flatnonzero([group == key for group in groups]) for key in sorted(set(groups))}
    sources = list(product(regions, MATERIALS))
    destinations = [(region, activity) for region, level, activity in grouped if level == "Activity"]
    use_records = [(*source, *destination) for source, destination in product(sources, destinations)]
    uses = code_frame(use_records, ["origin", "material", "destination", "activity"], "use", "u")
    coeff = np.zeros((len(uses), len(nodes)))
    for offset, (origin, material) in enumerate(sources):
        commodity_rows = grouped[origin, "Commodity", material]
        consumption = network[commodity_rows].sum(axis=0)
        for column, (region, activity) in enumerate(destinations):
            indices = grouped[region, "Activity", activity]
            coeff[offset * len(destinations) + column, indices] = consumption[indices]
    sparse.save_npz(model / "material_coefficients.npz", sparse.csr_matrix(coeff))
    np.save(model / "leontief_response.npy", response, allow_pickle=False)
    inverse_prices = np.column_stack([
        [1.0 / material_prices.at[(origin, sensitivity), material] for origin, material, _, _ in use_records]
        for sensitivity in cases["sensitivity"]
    ])

    # The original recycling calculation freezes each aggregate recipe at 2022.
    recovery_records = [
        (region, technology[1], material)
        for region, technology, material in product(retired.index.levels[1], TECHNOLOGIES, MATERIALS)
    ]
    recovery = code_frame(recovery_records, ["esm_region", "technology", "material"], "recovery", "r")
    recipes = np.zeros((len(recovery), len(cases)))
    retirements = np.zeros_like(recipes)
    base_outputs = {
        (scenario, sensitivity): response @ shock_values[:, i]
        for i, (scenario, sensitivity, year) in enumerate(case_keys)
        if year == YEARS[0]
    }
    for i, (region, tech, material) in enumerate(product(retired.index.levels[1], TECHNOLOGIES, MATERIALS)):
        technology_id, price_key, _, activity, _, share = tech
        mrio_region = region if region in regions else "Rest of the World"
        destination = grouped[mrio_region, "Activity", activity]
        material_rows = np.concatenate([grouped[origin, "Commodity", material] for origin in regions])
        material_coefficients = network[np.ix_(material_rows, destination)].sum(axis=0)
        for j, (scenario, sensitivity, year) in enumerate(case_keys):
            output = base_outputs[scenario, sensitivity][destination]
            fraction = np.dot(material_coefficients, output) / output.sum() if output.sum() != 0 else 0
            recipes[i, j] = (
                fraction * technology_prices.at[(mrio_region, sensitivity), price_key]
                / material_prices.at[(mrio_region, sensitivity), material]
            )
            retirements[i, j] = retired.loc[scenario, region, technology_id, year] * share

    dims = {"node": node_meta, "case": cases, "shock": shocks, "use": uses, "recovery": recovery}
    sets_path = model / "sets.xlsx"
    with pd.ExcelWriter(sets_path, engine="openpyxl") as writer:
        for name, metadata in dims.items():
            metadata.index.to_frame(index=False).to_excel(writer, sheet_name=f"_set_{name.upper()}", index=False)
    return dims, {
        # The sequential link replaces the initial database grid with the solved MRIO output.
        "Production": (np.zeros((len(nodes), len(cases))), node_meta),
        "DemandShock": (shock_values, shocks),
        "InverseMaterialPrice": (inverse_prices, uses),
        "RetiredCapacity": (retirements, recovery),
        "FrozenRecipe": (recipes, recovery),
    }
