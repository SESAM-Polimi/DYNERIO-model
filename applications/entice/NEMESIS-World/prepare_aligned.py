"""Rebase NEMESIS generation on a common independent 2025 operating fleet."""

import argparse
import csv
import json
import math
import shutil
import sys
from collections import defaultdict
from datetime import date
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from import_t42 import write_csv
from prepare_case import records
from prepare_diagnostic import FACTORS, IRENA_CF, reconstruct_cohorts
from run_case import HOURS, add_unique, finite, prepare_capacity
from workspace import add_workspace_argument

BASE = 2025
HISTORY = range(2022, BASE)
VARIANT = 'aligned_2025'
MIN_COVERAGE = .90
MIN_YEARS = 2
# Screen large discrepancies before extrapolating historical estimates to 2050.
REFERENCE_RATIO = (.40, 1.75)
# Keep generation inequalities distinct at the LP solver's numerical precision.
SOLVER_BAND = 1e-6


def regional_factors(path, mapping, pairs):
    """Estimate utilisation from paired annual generation and average stock."""
    region = {r['iso3']: r['region'] for r in records(mapping)}
    region['XKX'] = 'WE'
    observations = {}
    for row in records(path):
        year = int(row['year'])
        key = row['iso3'], row['technology'], row['indicator'], year
        value = row['value']
        add_unique(observations, key, finite(value, key) if value != '' else None, path.name)
    countries = {(country, tech) for country, tech, _, _ in observations}
    capacity_hours, paired_hours, generation, usable_years = (
        defaultdict(float), defaultdict(float), defaultdict(float), defaultdict(set)
    )
    for country, tech in sorted(countries):
        pair = region[country], tech
        for year in HISTORY:
            first, last = (observations.get((country, tech, 'capacity_MW', y)) for y in (year - 1, year))
            gwh = observations.get((country, tech, 'generation_GWh', year))
            if first is None and last is None:
                continue
            hours = (date(year + 1, 1, 1) - date(year, 1, 1)).days * 24
            if first is None or last is None:
                capacity_hours[pair] += (first or last or 0) * hours
                continue
            exposure = (first + last) * hours / 2
            capacity_hours[pair] += exposure
            if gwh is not None and exposure > 0:
                paired_hours[pair] += exposure
                generation[pair] += gwh
                usable_years[pair].add(year)
    result = {}
    for pair in pairs:
        exposure = paired_hours[pair]
        coverage = exposure / capacity_hours[pair] if capacity_hours[pair] else 0
        historical = generation[pair] * 1000 / exposure if exposure else None
        years = sorted(usable_years[pair])
        benchmark = FACTORS[pair[1]]
        minimum, maximum = (ratio * benchmark for ratio in REFERENCE_RATIO)
        if coverage < MIN_COVERAGE or len(years) < MIN_YEARS:
            basis = 'global_fallback_insufficient_coverage'
        elif historical is None or not minimum <= historical <= maximum:
            basis = 'global_fallback_history_outside_screen'
        else:
            basis = 'regional_history'
        if basis == 'regional_history':
            factor = historical
            source = f'{path.name}; IRENA 2022–2024 gross generation / average end-of-year stock'
        else:
            factor = benchmark
            source = f'IRENA RPGC 2025 Figure S1 global mean for new plants; {IRENA_CF}'
        result[pair] = factor, basis, source, historical, coverage, years, generation[pair], exposure
    return result


def read_case(folder):
    case = json.loads((folder / 'case.json').read_text(encoding='utf-8'))
    if case['cge'] != 'NEMESIS-World' or case['period_years'] != list(range(BASE, 2051, 5)):
        raise ValueError(f'{folder}: expected the NEMESIS 2025–2050 grid')
    generation = {}
    for row in records(folder / 'P.csv'):
        key = row['region_Name'], row['sector_Name'], int(row['period_Name'])
        add_unique(generation, key, finite(row['values'], key), 'P')
    if set(generation) != set(product(case['region'], case['sector'], case['period_years'])):
        raise ValueError(f'{folder}: P does not cover the native case grid')
    return case, generation


def write_case(original, output, case, raw, aligned, anchors, relative_band):
    output.mkdir(parents=True, exist_ok=True)
    metadata = {**case, 'case_variant': VARIANT, 'original_case': original.name,
                'relative_load_factor_band': relative_band,
                'generation_alignment': 'add scenario-specific absolute T4.2 changes from 2025 to independent opening generation'}
    (output / 'case.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    write_csv(output / 'P.csv', ('id', 'region_Name', 'sector_Name', 'period_Name', 'values'),
              ((i, *key, value) for i, (key, value) in enumerate(aligned.items(), 1)))
    provenance = records(original / 'generation_provenance.csv')
    keys = [(r['region'], r['technology'], int(r['year'])) for r in provenance]
    if set(keys) != set(raw) or len(keys) != len(raw):
        raise ValueError(f'{original}: P and provenance cover different coordinates')
    fields = (*provenance[0], 'raw_generation_GWh_per_year', 'raw_2025_GWh_per_year',
              'opening_anchor_GWh_per_year', 'alignment_delta_GWh_per_year', 'alignment_floor_applied')
    with (output / 'generation_provenance.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        for row, key in zip(provenance, keys):
            opening = raw[*key[:2], BASE]
            anchor = anchors[key[:2]]
            value = aligned[key]
            if not math.isclose(raw[key], float(row['generation_GWh_per_year']), rel_tol=1e-12):
                raise ValueError(f'{original}: P and provenance differ at {key}')
            writer.writerow({**row, 'generation_GWh_per_year': value,
                             'raw_generation_GWh_per_year': raw[key], 'raw_2025_GWh_per_year': opening,
                             'opening_anchor_GWh_per_year': anchor,
                             'alignment_delta_GWh_per_year': value - raw[key],
                             'alignment_floor_applied': int(anchor + (raw[key] - opening) < 0)})


def prepare(originals, output, calibration, relative_band, workspace):
    source = workspace / 'NEMESIS-World' / 'input_data'
    inputs = source / 'diagnostic'
    historic_source = source / 'irena_2021_2024_for_utilization.csv'
    mapping = source / 'region_mapping_candidate.csv'
    capacity = inputs / 'irena_capacity_2016_2025.csv'
    cohort_stock = reconstruct_cohorts(capacity, mapping)
    cases = [(folder, *read_case(folder)) for folder in originals]
    _, first, grid = cases[0]
    if any(values.keys() != grid.keys() for _, _, values in cases):
        raise ValueError('Cases must share the same native region/technology/year grid')
    pairs = list(product(first['region'], first['sector']))
    factors = regional_factors(historic_source, mapping, pairs)
    vintages = range(2016, BASE + 1)
    stock = {pair: math.fsum(cohort_stock[*pair, vintage] for vintage in vintages) for pair in pairs}
    anchors = {pair: stock[pair] * HOURS * factors[pair][0] / 1000 for pair in pairs}
    calibration.mkdir(parents=True, exist_ok=True)
    write_csv(calibration / 'initial_stock.csv',
              ('region', 'technology', 'base_year', 'commissioning_year', 'operating_capacity_MW',
               'source', 'irena_cohort_proxy_MW', 'diagnostic_bridge_MW'),
              ((*pair, BASE, vintage, cohort_stock[*pair, vintage],
                f'{capacity.name}; 2016–2025 net stock changes and WP2/T3.2 mapping',
                cohort_stock[*pair, vintage], 0)
               for pair, vintage in product(pairs, vintages) if cohort_stock[*pair, vintage] or vintage == BASE))
    write_csv(calibration / 'load_factors.csv', ('region', 'technology', 'year', 'av_min', 'av_max', 'source'),
              ((*pair, year, entry[0] * (1 - relative_band), min(1, entry[0] * (1 + relative_band)), entry[2])
               for pair, entry in factors.items() for year in first['period_years']))
    write_csv(calibration / 'utilization_basis.csv',
              ('region', 'technology', 'nominal_load_factor', 'basis', 'source', 'historical_load_factor',
               'paired_capacity_hours_share', 'usable_years', 'matched_generation_GWh', 'matched_capacity_MWh',
               'opening_stock_MW', 'opening_anchor_GWh_per_year'),
              ((*pair, *entry[:5], ','.join(map(str, entry[5])), *entry[6:], stock[pair], anchors[pair])
               for pair, entry in factors.items()))
    for name in ('lifetime.csv', 'technology_mix.csv', 'material_intensity.csv'):
        shutil.copyfile(inputs / name, calibration / name)

    prepared = []
    for folder, case, raw in cases:
        aligned = {key: max(0, anchors[key[:2]] + (value - raw[*key[:2], BASE]))
                   for key, value in raw.items()}
        _, _, checks, _, _ = prepare_capacity(case, calibration, aligned)
        prepared.append((folder, case, raw, aligned))
        print(f'{case["scenario"]}: {len(aligned)} cells, {sum(bool(v[-1]) for v in checks.values())} minimum relaxations')
    for folder, case, raw, aligned in prepared:
        write_case(folder, output / f'{folder.name}_{VARIANT}', case, raw, aligned, anchors, relative_band)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', type=Path, action='append', required=True)
    parser.add_argument('--output', type=Path, help='Destination for the aligned cases')
    parser.add_argument('--calibration', type=Path, help='Destination for aligned calibration CSVs')
    parser.add_argument('--relative-band', type=float, default=SOLVER_BAND,
                        help='Relative half-width around nominal load factors (default: solver tolerance only)')
    add_workspace_argument(parser)
    args = parser.parse_args()
    model_data = args.workspace / 'NEMESIS-World'
    output = args.output or model_data / 'cases'
    calibration = args.calibration or model_data / 'input_data' / VARIANT
    prepare(args.case, output, calibration,
            finite(args.relative_band, 'relative load-factor band', upper=1), args.workspace)
