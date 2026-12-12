"""Run the shared CVXLab CapStock -> dynER formulation with sourced inputs."""

import argparse
import json
import math
import shutil
import sqlite3
from collections import defaultdict
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from import_t42 import write_csv
from prepare_case import records
from workspace import add_workspace_argument

HOURS = 8760
TOL_MW = 1e-5
REQUIRED_INPUTS = ('initial_stock', 'lifetime', 'load_factors', 'technology_mix', 'material_intensity')


def finite(value, label, lower=0, upper=math.inf):
    number = float(value)
    if not math.isfinite(number) or not lower <= number <= upper:
        raise ValueError(f'{label}: invalid value {value!r}')
    return number


def documented_rows(folder, name):
    rows = records(folder / f'{name}.csv')
    if not rows or any(not row['source'].strip() for row in rows):
        raise ValueError(f'{name}.csv requires data and a source on every row')
    return rows


def add_unique(table, key, value, label):
    if key in table:
        raise ValueError(f'{label}: duplicate key {key}')
    table[key] = value


def prepare_capacity(case, folder, generation):
    years = case['period_years']
    opening = years[0]
    pairs = list(product(case['region'], case['sector']))
    stock, life, factors = {}, {}, {}
    for row in documented_rows(folder, 'initial_stock'):
        pair = row['region'], row['technology']
        vintage = int(row['commissioning_year'])
        if pair not in pairs or int(row['base_year']) != opening or vintage > opening:
            raise ValueError(f'Invalid initial stock coordinate {pair}, {vintage}')
        add_unique(stock, (*pair, vintage), finite(row['operating_capacity_MW'], pair), 'initial stock')
    for row in documented_rows(folder, 'lifetime'):
        technology = row['technology']
        mean = finite(row['mean_lifetime_years'], technology, lower=1e-6)
        shape = finite(row['weibull_shape'], technology, lower=1e-6)
        scale = mean / math.gamma(1 + 1 / shape)
        add_unique(life, technology, (scale, shape), 'lifetime')
    for row in documented_rows(folder, 'load_factors'):
        key = row['region'], row['technology'], int(row['year'])
        maximum = finite(row['av_max'], key, lower=1e-9, upper=1)
        minimum = finite(row['av_min'], key, upper=maximum)
        add_unique(factors, key, (minimum, maximum), 'load factors')

    vintages = sorted({key[-1] for key in stock} | set(years))
    initial_pairs = {key[:2] for key in stock}
    required = set(product(case['region'], case['sector'], years))
    if set(generation) != required:
        raise ValueError('P does not cover the native case grid')
    if set(factors) != required or initial_pairs != set(pairs) or not set(case['sector']) <= life.keys():
        raise ValueError('Incomplete stock, lifetime or load factors on the case grid')

    data = defaultdict(dict)
    data['P'] = generation
    for vintage, year in product(vintages, years):
        data['entry'][vintage, year] = int(vintage == year)
    for i, t in enumerate(years):
        data['period_weight'][t,] = len(years) - i
        for j, u in enumerate(years):
            data['accumulation'][t, u] = int(i <= j)
            data['previous'][t, u] = int(i + 1 == j)
    minimum_checks, minimal_additions, active_cohorts = {}, {}, set()
    for pair in pairs:
        scale, shape = life[pair[1]]
        for vintage, year in product(vintages, years):
            key = (*pair, vintage, year)
            age, age0 = max(year - vintage, 0), max(opening - vintage, 0)
            hazard = (age / scale) ** shape
            initial = stock.get((*pair, vintage), 0)
            data['survival'][key] = math.exp(-hazard) if year >= vintage else 0
            data['initial_operating'][key] = initial * math.exp((age0 / scale) ** shape - hazard)
            data['initial_opening'][key] = initial if year == opening else 0

        previous_p, decline_overhang = None, False
        for i, year in enumerate(years):
            key = (*pair, year)
            p = generation[key]
            original_min, maximum = factors[key]
            surviving = math.fsum(data['initial_operating'][*pair, v, year] for v in vintages)
            surviving += math.fsum(
                minimal_additions[*pair, v] * data['survival'][*pair, v, year]
                for v in years[:i]
            )
            required_mw = p * 1000 / (HOURS * maximum)
            if i == 0 and required_mw > surviving + TOL_MW:
                raise ValueError(f'{key}: opening stock cannot deliver P at av_max')
            added = max(required_mw - surviving, 0) if i else 0
            minimal_additions[key] = added
            floor_excess = surviving + added - p * 1000 / (HOURS * original_min) if original_min else 0
            applied_min, reason = original_min, ''
            if floor_excess > TOL_MW:
                if i == 0 or (p >= previous_p and not decline_overhang):
                    raise ValueError(f'{key}: av_min is incompatible outside an active generation decline')
                applied_min = 0
                reason = 'generation_decline' if p < previous_p else 'surviving_capacity_after_decline'
            decline_overhang = bool(reason)
            previous_p = p
            data['av_min'][key] = applied_min
            data['av_max'][key] = maximum
            minimum_checks[key] = (original_min, applied_min, reason)
            if added > 0:
                active_cohorts.add((*pair, year))
    active_cohorts.update(key for key, mw in stock.items() if mw > 0)
    return vintages, data, minimum_checks, minimal_additions, active_cohorts


def material_coefficients(folder, pairs, vintages, active_cohorts):
    mixes, bom, capacity_basis = defaultdict(dict), defaultdict(list), defaultdict(set)
    for row in documented_rows(folder, 'technology_mix'):
        key = row['region'], row['technology'], int(row['commissioning_year'])
        design = row['design'].strip()
        if not design:
            raise ValueError(f'Missing technology design for {key}')
        add_unique(mixes[key], design, finite(row['share_of_new_capacity'], key, upper=1), 'mix')
    for row in documented_rows(folder, 'material_intensity'):
        technology, design, material = (row[k].strip() for k in ('technology', 'design', 'material'))
        start, end = int(row['vintage_from']), int(row['vintage_to'])
        component = row['component'].strip()
        basis = row['capacity_basis'].strip()
        if start > end or not all((technology, design, material, component, basis)):
            raise ValueError(f'Invalid BOM interval, component or capacity basis: {row}')
        intensity = finite(row['kg_per_MW'], (technology, design, material))
        bom[technology, design, material].append((start, end, component, intensity))
        capacity_basis[technology].add(basis)
    if any(len(bases) != 1 for bases in capacity_basis.values()):
        raise ValueError('Harmonize the capacity basis of all BOM rows for each technology')

    materials_by_tech = defaultdict(set)
    for technology, _, material in bom:
        materials_by_tech[technology].add(material)
    materials = sorted({material for _, _, material in bom})
    weighted = {}
    for region, technology in pairs:
        monitored = materials_by_tech[technology]
        if not monitored:
            raise ValueError(f'No tracked material for {technology}')
        for vintage in vintages:
            key = region, technology, vintage
            shares = mixes.get(key, {})
            if key in active_cohorts and (not shares or not math.isclose(sum(shares.values()), 1, abs_tol=1e-9)):
                raise ValueError(f'Missing or incomplete technology mix for {key}')
            for material in materials:
                total = 0
                if material in monitored and key in active_cohorts:
                    for design, share in shares.items():
                        if not share:
                            continue
                        parts = {}
                        for start, end, component, intensity in bom[technology, design, material]:
                            if start <= vintage <= end:
                                add_unique(parts, component, intensity, 'overlapping BOM interval')
                        if not parts:
                            raise ValueError(f'Missing BOM for {key}, {design}, {material}; enter explicit zero if applicable')
                        total += share * math.fsum(parts.values())
                weighted[region, technology, material, vintage] = total
    return materials, weighted


def initialize_cvxlab(work, sets, data):
    import cvxlab as cl
    import pandas as pd

    model_dir = work / 'model'
    shutil.copytree(Path(__file__).with_name('formulation'), model_dir)
    model = cl.Model(model_dir_name=model_dir.name, main_dir_path=str(work),
                     model_settings_from='yml', multiple_input_files=True,
                     input_data_files_type='csv', detailed_validation=True, log_level='error')
    with pd.ExcelWriter(model_dir / 'sets.xlsx', engine='openpyxl') as book:
        for name, members in sets.items():
            frame = pd.DataFrame({f'{name}_Name': list(map(str, members))})
            if name == 'period':
                frame['period_stage'] = ['opening', *(['projection'] * (len(members) - 1))]
            frame.to_excel(book, sheet_name=f'_set_{name.upper()}', index=False)
    model.initialize_model_environment()
    for path in sorted(model.paths.input_data_dir.glob('*.csv')):
        fields_rows = records(path)
        fields = tuple(fields_rows[0])
        coords = [c for c in fields if c.endswith('_Name')]
        values = data.get(path.stem)
        for row in fields_rows:
            key = tuple(int(row[c]) if c in ('period_Name', 'period_to_Name', 'vintage_Name') else row[c]
                        for c in coords)
            if values is None and path.stem not in {'new_by_vintage', 'operating_by_vintage', 'retired_by_vintage'}:
                raise ValueError(f'Missing CVXLab input for {path.name}')
            # The sequential solve replaces these three starting values before dynER.
            row['values'] = 0 if values is None else values[key]
        write_csv(path, fields, ((r[c] for c in fields) for r in fields_rows))
    model.refresh_database_and_initialize_problem(force_overwrite=True)
    return model


def read_solution(database, table, axes):
    with sqlite3.connect(database) as db:
        fields = ', '.join(f'"{axis}_Name"' for axis in axes)
        rows = db.execute(f'SELECT {fields}, "values" FROM "{table}"').fetchall()
    return {tuple(int(v) if a in ('period', 'vintage') else v for a, v in zip(axes, row)): row[-1]
            for row in rows}


def verify_solution(case, data, minimal_additions, vintages, materials, solved):
    years = case['period_years']
    for region, tech in product(case['region'], case['sector']):
        previous_mw, previous_material = None, {}
        for year in years:
            key = region, tech, year
            cohorts = [(region, tech, vintage, year) for vintage in vintages]
            op, new, retired = (solved[name][key] for name in ('operating_capacity', 'new_capacity', 'retired_capacity'))
            assert_close(new, minimal_additions[key], key)
            for total, name in ((op, 'operating_by_vintage'), (new, 'new_by_vintage'), (retired, 'retired_by_vintage')):
                vals = [solved[name][c] for c in cohorts]
                if min(vals) < -TOL_MW:
                    raise ValueError(f'{key}: negative {name}')
                assert_close(total, math.fsum(vals), (key, name))
            if previous_mw is None:
                opening = math.fsum(data['initial_opening'][c] for c in cohorts)
                assert_close(retired, 0, (key, 'opening retirements'))
            else:
                opening = previous_mw
            assert_close(op, opening + new - retired, key)
            previous_mw = op
            equivalent_mw = data['P'][key] * 1000 / HOURS
            if (equivalent_mw > data['av_max'][key] * op + TOL_MW
                    or equivalent_mw < data['av_min'][key] * op - TOL_MW):
                raise ValueError(f'{key}: utilization outside applied bounds')
            for material in materials:
                mkey = region, tech, material, year
                mstock, mnew, meol = (solved[name][mkey] for name in
                                     ('materials_stock', 'materials_new', 'materials_end_of_life'))
                assert_close(mstock, previous_material.get(material, mstock) + mnew - meol, mkey)
                previous_material[material] = mstock
                for amount, name in ((mstock, 'operating_by_vintage'), (mnew, 'new_by_vintage'),
                                     (meol, 'retired_by_vintage')):
                    expected = math.fsum(
                        solved[name][c] * data['material_intensity'][region, tech, material, c[2]] / 1000
                        for c in cohorts
                    )
                    assert_close(amount, expected, (mkey, name))


def assert_close(actual, expected, key):
    if not math.isclose(actual, expected, rel_tol=1e-8, abs_tol=TOL_MW):
        raise ValueError(f'{key}: {actual} differs from {expected}')


def write_results(output, case, calibration, solver, generation, checks, data, solved):
    axes = ('region', 'technology', 'year')
    output.mkdir(parents=True, exist_ok=True)

    def capacity_rows():
        for key in sorted(generation):
            p = generation[key]
            op, new, dis = (solved[name][key] for name in ('operating_capacity', 'new_capacity', 'retired_capacity'))
            yield (*key, p, op, new, dis, p * 1000 / (HOURS * op) if op > 0 else '',
                   *checks[key], data['av_max'][key])

    write_csv(output / 'capstock.csv', (*axes, 'P_GWh_per_year', 'operating_MW', 'new_MW', 'retired_MW',
              'realized_load_factor', 'av_min_original', 'av_min_applied', 'min_adjustment', 'av_max'),
              capacity_rows())
    write_csv(output / 'capstock_by_vintage.csv',
              ('region', 'technology', 'commissioning_year', 'year', 'operating_MW', 'new_MW', 'retired_MW'),
              ((*key, vals, solved['new_by_vintage'][key], solved['retired_by_vintage'][key])
               for key, vals in sorted(solved['operating_by_vintage'].items())))
    write_csv(output / 'dyner.csv', ('region', 'technology', 'material', 'year', 'in_use_t', 'new_t', 'end_of_life_t'),
              ((*key, vals, solved['materials_new'][key], solved['materials_end_of_life'][key])
               for key, vals in sorted(solved['materials_stock'].items())))
    write_csv(output / 'effective_bom.csv', ('region', 'technology', 'material', 'commissioning_year', 'kg_per_MW'),
              ((*key, val) for key, val in sorted(data['material_intensity'].items())))
    metadata = {**case, 'calibration': calibration.name, 'solver': solver, 'status': 'optimal',
                'relaxed_minimum_cells': sum(bool(row[2]) for row in checks.values())}
    (output / 'run.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')


def run(case_folder, calibration, output, solver):
    case = json.loads((case_folder / 'case.json').read_text(encoding='utf-8'))
    missing = [name for name in REQUIRED_INPUTS if not (calibration / f'{name}.csv').is_file()]
    if missing:
        raise ValueError(f"Missing calibration inputs in {calibration}: {', '.join(missing)}")
    p = {}
    for row in records(case_folder / 'P.csv'):
        key = row['region_Name'], row['sector_Name'], int(row['period_Name'])
        add_unique(p, key, finite(row['values'], key), 'P')
    vintages, data, checks, additions, active = prepare_capacity(case, calibration, p)
    materials, data['material_intensity'] = material_coefficients(
        calibration, product(case['region'], case['sector']), vintages, active
    )
    sets = {k: case[k] for k in ('region', 'sector')}
    sets.update(period=case['period_years'], vintage=vintages, material=materials)
    period = ('region', 'sector', 'period')
    vintage = ('region', 'sector', 'vintage', 'period')
    material = ('region', 'sector', 'material', 'period')
    with TemporaryDirectory(prefix='entice-cvxlab-') as tmp:
        model = initialize_cvxlab(Path(tmp), sets, data)
        model.run_model(solver=solver, solution_mode='sequential',
                        sequential_solution_chain=['CapStock', 'dynER'], force_overwrite=True)
        status = model.core.problem.problem_status
        if len(status) != 2 * len(case['region']) * len(case['sector']) or set(status.values()) != {'optimal'}:
            raise ValueError(f'CVXLab did not solve all subproblems: {status}')
        model.load_results_to_database(force_overwrite=True)
        solved = {}
        for names, axes in ((('new_capacity', 'operating_capacity', 'retired_capacity'), period),
                            (('new_by_vintage', 'operating_by_vintage', 'retired_by_vintage'), vintage),
                            (('materials_new', 'materials_stock', 'materials_end_of_life'), material)):
            solved.update((name, read_solution(model.paths.sqlite_database, name, axes)) for name in names)
    verify_solution(case, data, additions, vintages, materials, solved)
    write_results(output, case, calibration, solver, p, checks, data, solved)
    print(f'{case["scenario"]}: CapStock and dynER optimal for {len(status) // 2} region/technology pairs')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', type=Path, help='directory prepared with prepare_case.py')
    parser.add_argument('--calibration', type=Path, help='folder with the documented calibration CSVs')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--solver', default='HIGHS')
    add_workspace_argument(parser)
    args = parser.parse_args()
    try:
        case = json.loads((args.case / 'case.json').read_text(encoding='utf-8'))
        calibration = args.calibration or args.workspace / case['cge'] / 'input_data' / 'calibration'
        run(args.case, calibration, args.output, args.solver)
    except (ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
