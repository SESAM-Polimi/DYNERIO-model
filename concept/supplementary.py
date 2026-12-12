"""Coordinates and read-only access to the publisher's DYNERIO supplementary workbook."""

from functools import cached_property

import numpy as np
from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries


REGIONS = ("OECD", "RoW")
SECTORS = ("P.1", "P.2", "P.3.a", "P.3.b")
POWER = SECTORS[2:]
MATERIALS = ("Nd", "Si")
MRIO_PERIODS = tuple(range(18))
CAP_PERIODS = tuple(range(12))
FLOW_PERIODS = CAP_PERIODS[1:]
PREVIOUS_PERIODS = CAP_PERIODS[:-1]
AGES = tuple(range(1, 19))


class Supplement:
    """Read cached numeric cells without editing the workbook or running Excel."""

    def __init__(self, path):
        self.path = path

    @cached_property
    def sheets(self):
        with self.path.open("rb") as file:
            workbook = load_workbook(file, read_only=True, data_only=True, keep_links=False)
            try:
                required = ["MRIO", "CapStock", "dynER", *(f"MRIO_y={year}" for year in MRIO_PERIODS)]
                missing = set(required) - set(workbook.sheetnames)
                if missing:
                    raise ValueError(f"{self.path.name} is missing supplementary sheets: {', '.join(sorted(missing))}")
                return {name: list(workbook[name].values) for name in required}
            finally:
                workbook.close()

    def block(self, sheet, cells, *, blanks_as_zero=False):
        left, top, right, bottom = range_boundaries(cells)
        values = [row[left - 1:right] for row in self.sheets[sheet][top - 1:bottom]]
        if blanks_as_zero:
            values = [[0 if value is None else value for value in row] for row in values]
        array = np.asarray(values, dtype=float)
        if array.shape != (bottom - top + 1, right - left + 1) or not np.isfinite(array).all():
            raise ValueError(f"Missing or non-finite numeric cells in {sheet}!{cells}")
        return array

    def scalar(self, sheet, cell):
        return self.block(sheet, cell).item()
