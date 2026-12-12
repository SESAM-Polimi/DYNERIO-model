"""Check the CVXLab result database against the locally downloaded RCR supplement."""

from argparse import ArgumentParser
from itertools import product
from pathlib import Path
import math
import sqlite3

import numpy as np

from supplementary import CAP_PERIODS, FLOW_PERIODS, MATERIALS, MRIO_PERIODS, POWER, REGIONS, SECTORS, Supplement


DEFAULT_DATABASE = Path(__file__).resolve().parent / "results" / "database.db"


def workbook_tables(book):
    mrio = {"region": REGIONS, "sector": SECTORS, "period": MRIO_PERIODS}
    cap = {"region": REGIONS, "sector": POWER, "period": CAP_PERIODS}
    materials = {"region": REGIONS, "material": MATERIALS, "period": FLOW_PERIODS}

    def periods(cells):
        return np.stack([book.block(f"MRIO_y={year}", cells, blanks_as_zero=True) for year in MRIO_PERIODS])

    for name, cells in {"X": "Q8:Q15", "W": "E18:L18", "EZ": "E21:L21", "EY": "S8:S15"}.items():
        yield name, mrio, periods(cells).reshape(len(MRIO_PERIODS), -1).T, 1e-5
    transaction_axes = {
        "period": MRIO_PERIODS, "region": REGIONS, "sector": SECTORS, "region_to": REGIONS, "sector_to": SECTORS,
    }
    yield "Z", transaction_axes, periods("E8:L15"), 1e-5

    capacity_cells = {
        "K_new": "H62:S65", "K_op": "H44:S47", "K_dis_new": "H68:S71",
        "K_dis_initial": "H74:S77", "K_dis": "H80:S83", "C_op": "H95:S98", "C_invest": "H101:S104",
    }
    for name, cells in capacity_cells.items():
        yield name, cap, book.block("CapStock", cells), 1e-4

    yield "TP", cap | {"period": FLOW_PERIODS}, book.block("dynER", "F45:P48"), 1e-3
    yield "D_global", {"material": MATERIALS, "period": FLOW_PERIODS}, book.block("dynER", "F74:P75"), 1e-3
    material_cells = {"D_gross": "F51:P54", "TR": "F63:P66", "D_net": "F69:P72", "Extraction": "F78:P81"}
    for name, cells in material_cells.items():
        yield name, materials, book.block("dynER", cells), 1e-3


def verify(database, supplement):
    book = Supplement(supplement)
    mismatches = []
    coordinate_count = 0
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
        for table, axes, values, tolerance in workbook_tables(book):
            columns = ", ".join(f'"{axis}_Name"' for axis in axes)
            rows = db.execute(f'SELECT {columns}, "values" FROM "{table}"')
            actual = {tuple(map(str, row[:-1])): row[-1] for row in rows}
            expected = dict(zip(product(*(map(str, labels) for labels in axes.values())), values.ravel(), strict=True))
            if actual.keys() != expected.keys():
                raise ValueError(f"{table} has an unexpected output grid")
            for key, value in expected.items():
                found = actual[key]
                if found is None or not math.isclose(found, value, rel_tol=1e-8, abs_tol=tolerance):
                    mismatches.append(f"{table} {key}: CVXLab {found}, Excel {value:.10g}")
            coordinate_count += len(expected)
        actual_cost = db.execute('SELECT SUM("values") FROM "Cost"').fetchone()[0]
        expected_cost = book.scalar("CapStock", "B11")
        if actual_cost is None or not math.isclose(actual_cost, expected_cost, rel_tol=1e-9, abs_tol=1e-8):
            mismatches.append(f"CapStock objective: CVXLab {actual_cost}, Excel {expected_cost}")

    if mismatches:
        raise ValueError(f"{len(mismatches)} supplementary checks failed:\n" + "\n".join(mismatches[:8]))
    print(f"Matched {coordinate_count} supplementary results; CapStock objective {actual_cost:.11f} trillion EUR.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--supplement", type=Path, required=True, help="Local copy of the publisher’s supplementary XLSX.")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args()
    verify(args.database.resolve(strict=True), args.supplement.resolve(strict=True))
