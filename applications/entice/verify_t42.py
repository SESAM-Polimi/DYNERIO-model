"""Reconcile the six-model catalog and the two NEMESIS pilot cases."""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from import_t42 import ADD, BASE, CAP, GENER, RELEVANT, SOURCES, number, raw_series, source_tables
from prepare_case import TECHNOLOGIES, records, select_generation
from workspace import add_workspace_argument

PILOTS = ('reference', 'tariff_grp1')


def compare_baseline(workbook, by_model):
    matched = Counter()
    unmatched = []
    for _, headers, rows in source_tables(workbook):
        for keys, cells, row_number in raw_series(headers, rows):
            model, _, _, variable, _ = keys
            if model not in by_model or not variable.startswith(GENER) or variable not in RELEVANT:
                continue
            for year, cell in cells:
                value = number(cell)
                if value is None:
                    continue
                actual = by_model[model].get((*keys, year))
                if actual is None or not math.isclose(actual, value, rel_tol=1e-10, abs_tol=1e-12):
                    unmatched.append((row_number, year, model, variable, float(value), actual))
                else:
                    matched[model] += 1
    if unmatched:
        raise ValueError(f'{len(unmatched)} baseline cells disagree with the original export: {unmatched[:4]}')
    return dict(matched)


def verify_catalog(workspace):
    baseline_data, catalog, native = {}, records(workspace / 'scenarios.csv'), {}
    model_counts = Counter(row['cge'] for row in catalog)
    if set(model_counts) != set(SOURCES):
        raise ValueError(f'Unexpected model selection: {model_counts}')
    for cge in SOURCES:
        model_folder = workspace / cge / 'input_data'
        cases = records(model_folder / 'scenarios.csv')
        if cases != [row for row in catalog if row['cge'] == cge]:
            raise ValueError(f'{cge}: inconsistent catalogs')
        paths = (model_folder / 't42_generation.csv', model_folder.parent / 'reference_data/t42_aggregates.csv')
        imported = [r for path in paths
                    for r in records(path)
                    if r['observation'] == 'reported']
        for r in imported:
            baseline_data.setdefault(r['model'], {})[(*(r[f] for f in BASE), int(r['year']))] = float(r['value'])
        for case in cases:
            if case['generation_status'] != 'native_pv_onshore_offshore':
                continue
            regions, years, production = select_generation(model_folder, case, {})
            if len(production) != len(regions) * len(years) * len(TECHNOLOGIES):
                raise ValueError(f"Incomplete grid for {case['scenario']}")
            native[case['scenario']] = {
                'p_cells': len(production), 'reported_zero_p_cells': sum(r[3] == 0 for r in production),
            }
    return dict(model_counts), baseline_data, native


def nemesis_hierarchy(workspace):
    folder = workspace / 'NEMESIS-World'
    checks = {}
    for kind, prefix in (('generation', GENER), ('capacity', CAP), ('additions', ADD)):
        grouped = {}
        scope = 'input_data' if kind == 'generation' else 'reference_data'
        for r in records(folder / scope / f't42_{kind}.csv'):
            if r['observation'] == 'reported':
                key = r['scenario'], r['region'], r['year']
                grouped.setdefault(key, {})[r['variable'].removeprefix(prefix + '|')] = float(r['value'])
        checks[kind] = {}
        for parent, first, second in (
            ('Solar', 'Solar|PV', 'Solar|CSP'), ('Wind', 'Wind|Onshore', 'Wind|Offshore')
        ):
            errors = [abs(row[parent] - row[first] - row[second]) for row in grouped.values()]
            count = sum(err > 1e-6 for err in errors)
            if count and kind != 'additions':
                raise ValueError(f'T4.2 {kind} disagrees with reported {parent} components')
            checks[kind][parent] = {'observations': len(errors), 'above_1e-6': count,
                                    'max_absolute_difference': max(errors)}
    return checks


def summarize_case(path, workspace):
    case = json.loads((path / 'case.json').read_text(encoding='utf-8'))
    generation = records(path / 'P.csv')
    run = json.loads((path / 'diagnostic' / 'run.json').read_text(encoding='utf-8'))
    capacity = records(path / 'diagnostic' / 'capstock.csv')
    comparison = {(r['region'], r['technology'], r['year']): r
                  for r in records(path / 'diagnostic' / 'comparison' / 'capacity_comparison.csv')}
    for row in capacity:
        key = row['region'], row['technology'], row['year']
        ref = comparison[key]
        if not math.isclose(float(row['operating_MW']), float(ref['dynerio_operating_MW'])):
            raise ValueError(f'{path}: stale capacity comparison at {key}')
        row.update(t42_reference_MW=ref['t42_reference_MW'], difference_MW=ref['difference_MW'])
    dyner = records(path / 'diagnostic' / 'dyner.csv')
    by_tech = {}
    base = case['base_year']
    for tech in case['sector']:
        cells = [r for r in capacity if r['technology'] == tech]
        by_tech[tech] = {
            'generation_GWh_per_year_2050': sum(float(r['P_GWh_per_year']) for r in cells if r['year'] == '2050'),
            't42_capacity_MW_2050': sum(float(r['t42_reference_MW']) for r in cells if r['year'] == '2050'),
            'operating_MW_2050': sum(float(r['operating_MW']) for r in cells if r['year'] == '2050'),
            'max_abs_error_MW': max(abs(float(r['difference_MW'])) for r in cells),
            'projection_mae_MW': sum(abs(float(r['difference_MW'])) for r in cells if int(r['year']) != base)
                                 / sum(int(r['year']) != base for r in cells),
            'capacity_weighted_abs_error': sum(abs(float(r['difference_MW'])) for r in cells if int(r['year']) != base)
                                           / sum(float(r['t42_reference_MW']) for r in cells if int(r['year']) != base),
        }
    declines = 0
    last = {}
    for row in capacity:
        key = row['region'], row['technology']
        p = float(row['P_GWh_per_year'])
        declines += key in last and p < last[key]
        last[key] = p
    if (run['status'] != 'optimal' or len(generation) != len(capacity)
            or len(generation) != 396 or len(case['region']) != 22 or len(case['period_years']) != 6):
        raise ValueError(f'{path}: solve or case dimensions failed')
    opening_check = [
        row for row in records(workspace / 'NEMESIS-World/input_data/diagnostic/opening_check.csv')
        if row['scenario'] == case['scenario']
    ]
    return {
        'scenario': case['scenario'], 'diagnostic_status': run['status'],
        'regions': len(case['region']), 'periods': len(case['period_years']), 'p_cells': len(generation),
        'reported_zero_p_cells': sum(float(r['values']) == 0 for r in generation),
        'generation_decline_cells': declines, 'relaxed_minimum_cells': run['relaxed_minimum_cells'],
        'opening_cells_infeasible_at_irena_proxy': sum(
            float(row['observed_proxy_shortfall_MW']) > 1e-5 for row in opening_check),
        'opening_shortfall_MW_at_irena_proxy': sum(float(row['observed_proxy_shortfall_MW']) for row in opening_check),
        'common_diagnostic_opening_bridge_MW': sum(float(row['common_diagnostic_bridge_MW']) for row in opening_check),
        'material_rows': len(dyner), 'tracked_materials': sorted({r['material'] for r in dyner}),
        'by_technology': by_tech,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, help='Local T4.2 baseline workbook')
    parser.add_argument('--output', type=Path, required=True)
    add_workspace_argument(parser)
    args = parser.parse_args()
    workspace = args.workspace
    baseline = args.baseline or workspace.parent / 'T4.2 Baseline Electricity Generation.xlsx'
    model_counts, baseline_data, native = verify_catalog(workspace)
    cases_folder = workspace / 'NEMESIS-World' / 'cases'
    summary = {
        'baseline_workbook': baseline.name,
        'baseline_generation_cells_matching_original': compare_baseline(baseline, baseline_data),
        'scenario_counts': model_counts,
        'nemesis_native_generation_grid': native,
        'nemesis_series_hierarchy': nemesis_hierarchy(workspace),
        'nemesis_pilots': [summarize_case(cases_folder / name, workspace) for name in PILOTS],
    }
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(f'{sum(model_counts.values())} scenarios and {len(native)} native NEMESIS grids verified')


if __name__ == '__main__':
    main()
