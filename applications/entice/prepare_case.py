"""Select a CGE scenario and prepare CVXLab's exogenous generation table P (GWh/year)."""

import argparse
import csv
import json
import math
from pathlib import Path

from import_t42 import GENER, write_csv
from workspace import DEFAULT_WORKSPACE, add_workspace_argument


ELECTRICITY_UNITS = {'EJ/yr': 1_000_000_000 / 3600, 'PJ/yr': 1_000_000 / 3600,
                     'TWh/yr': 1000, 'GWh/yr': 1}
TECHNOLOGIES = {
    'PV': 'Solar|PV',
    'Wind onshore': 'Wind|Onshore',
    'Wind offshore': 'Wind|Offshore',
}


def records(path):
    with path.open(encoding='utf-8-sig', newline='') as source:
        return list(csv.DictReader(source))


def read_shares(path, model, scenario):
    shares = {}
    for row in records(path) if path else ():
        if row['scenario'] != scenario or row.get('model', model) != model:
            continue
        key = row['region'], int(row['year'])
        if key in shares:
            raise ValueError(f'Duplicate generation shares for {scenario}, {key}')
        shares[key] = row
    return shares


def fraction(row, column):
    value = float(row[column])
    if not 0 <= value <= 1:
        raise ValueError(f'Share outside [0, 1]: {column}={value}')
    if not row['source'].strip():
        raise ValueError(f'Missing source for {column}')
    return value


def generation_gwh(row):
    value = float(row['value']) * ELECTRICITY_UNITS[row['unit']]
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"Invalid generation for {row['region']}/{row['year']}/{row['variable']}")
    return value


def scenario_records(path, case):
    return [r for r in records(path) if (r['model'], r['scenario']) == (case['model'], case['scenario'])]


def select_generation(folder, case, shares):
    years = tuple(map(int, case['years'].split()))
    wanted = [r for r in scenario_records(folder / 't42_generation.csv', case)
              if int(r['year']) in years and r['observation'] == 'reported']
    regions = sorted(r['region'] for r in scenario_records(folder / 'scenario_regions.csv', case)
                     if r['scope'] == 'native')
    source = {}
    for row in wanted:
        key = row['region'], int(row['year']), row['variable'].removeprefix(f'{GENER}|')
        if key in source:
            raise ValueError(f'Duplicate source generation for {key}')
        source[key] = row

    outputs = []
    missing = []
    for region in regions:
        for year in years:
            cell_shares = shares.get((region, year), {})
            for technology, series in TECHNOLOGIES.items():
                row = source.get((region, year, series))
                weight = 1.0
                method = 'native'
                share_source = ''
                component = None
                if row is None:
                    if technology == 'PV':
                        aggregate, column = 'Solar', 'pv_share'
                        component = source.get((region, year, 'Solar|CSP'))
                    else:
                        other_series = {'Wind|Onshore': 'Wind|Offshore', 'Wind|Offshore': 'Wind|Onshore'}
                        component = source.get((region, year, other_series[series]))
                        aggregate, column = 'Wind', 'offshore_share'
                    row = source.get((region, year, aggregate))
                    if row is None:
                        missing.append((region, year, technology))
                        continue
                    if component is not None and cell_shares.get(column, '').strip():
                        weight = fraction(cell_shares, column)
                        if technology == 'Wind onshore':
                            weight = 1 - weight
                        share_source = cell_shares['source']
                        method = 'documented_residual'
                        total = generation_gwh(row)
                        residual = total - generation_gwh(component)
                        if not math.isclose(residual, total * weight, rel_tol=1e-8, abs_tol=1e-6):
                            raise ValueError(f'Inconsistent documented residual for {region}/{year}/{technology}')
                    elif component is None and cell_shares.get(column, '').strip():
                        weight = fraction(cell_shares, column)
                        if technology == 'Wind onshore':
                            weight = 1 - weight
                        share_source = cell_shares['source']
                        method = 'documented_split'
                    else:
                        missing.append((region, year, technology))
                        continue
                value = generation_gwh(row) * weight
                outputs.append((region, technology, year, value, method, row['variable'], row['unit'],
                                row['source_value'], row['source_file'], row['source_sheet'],
                                row['source_row'], weight, share_source,
                                *(component[f] if component else '' for f in
                                  ('variable', 'unit', 'source_value', 'source_file', 'source_sheet', 'source_row'))))
    if missing:
        sample = ', '.join(f'{r}/{y}/{t}' for r, y, t in missing[:4])
        raise ValueError(f'{len(missing)} generation values or explicit split shares missing, including {sample}')
    if not outputs:
        raise ValueError('This export has no usable PV and wind generation')
    return regions, years, outputs


def prepare(output, cge, case, shares_path, workspace=DEFAULT_WORKSPACE):
    folder = workspace / cge / 'input_data'
    regions, years, generation = select_generation(
        folder, case, read_shares(shares_path, case['model'], case['scenario']))
    if (output / 'case.json').exists():
        existing = json.loads((output / 'case.json').read_text(encoding='utf-8'))
        if (existing['model'], existing['scenario']) != (case['model'], case['scenario']):
            raise ValueError(f'{output} belongs to a different case')
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / 'P.csv', ('id', 'region_Name', 'sector_Name', 'period_Name', 'values'),
              ((i, *row[:4]) for i, row in enumerate(generation, 1)))
    write_csv(output / 'generation_provenance.csv',
              ('region', 'technology', 'year', 'generation_GWh_per_year', 'method', 'source_variable',
               'source_unit', 'source_value', 'source_file', 'source_sheet', 'source_row',
               'share', 'share_source', 'component_variable', 'component_unit', 'component_source_value',
               'component_source_file', 'component_source_sheet', 'component_source_row'),
              generation)
    metadata = {'cge': cge, 'model': case['model'], 'scenario': case['scenario'],
                'period_years': years, 'region': regions, 'sector': list(TECHNOLOGIES),
                'generation_unit': 'GWh/yr', 'base_year': years[0],
                'step_lengths_years': [b - a for a, b in zip(years, years[1:])]}
    (output / 'case.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    print(f'{cge} / {case["scenario"]}: {len(regions)} regions, {len(years)} steps, {len(generation)} generation targets')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true', help='list available native scenario names')
    parser.add_argument('--model', help='CGE folder name or original model label')
    parser.add_argument('--scenario', help='scenario label as reported by the CGE')
    parser.add_argument('--shares', type=Path, help='optional CSV with explicit PV and offshore generation shares')
    parser.add_argument('--output', type=Path, help='output directory for the selected case')
    add_workspace_argument(parser)
    args = parser.parse_args()
    catalog_path = args.workspace / 'scenarios.csv'
    if not catalog_path.is_file():
        parser.error(f'Missing {catalog_path}. Run import_t42.py first or select the existing workspace.')
    catalog = [r for r in records(catalog_path)
               if not args.model or args.model in (r['cge'], r['model'])]
    if not catalog:
        parser.error(f'Unknown CGE: {args.model}')
    if args.list:
        for row in catalog:
            print(f'{row["cge"]}\t{row["model"]}\t{row["scenario"]}\t{row["generation_status"]}')
        return
    if not all((args.model, args.scenario, args.output)):
        parser.error('Choose --model, --scenario and --output, or use --list')
    cases = [row for row in catalog if row['scenario'] == args.scenario]
    if len(cases) != 1:
        parser.error(f'Unknown or ambiguous scenario for {args.model}: {args.scenario}')
    try:
        prepare(args.output, cases[0]['cge'], cases[0], args.shares, args.workspace)
    except (ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
