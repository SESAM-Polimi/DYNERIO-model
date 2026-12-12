"""Import the original T4.2 submissions into model-specific input folders."""

import argparse
import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from workspace import DEFAULT_WORKSPACE


SOURCES = {
    'ENVISAGE': ('ENVISAGE/T42_IAMC_ENVISAGE_Nov.xlsx',),
    'GEM-E3': ('GEM-E3/Report_ENTICE_*.xlsx',),
    'GEMINI-E3': ('GEMINI-E3/IPCC_Results_run_3_v1.1.xlsx',),
    'NEMESIS-World': ('NEMESIS/*AllScenarios*data.csv',),
    'ICES': ('ICES/T4.2_ICES_INDICATORS_*.csv',),
    'FIDELIO': ('FIDELIO/FIDELIO5_T42_*.csv',),
}
BASE = ('model', 'scenario', 'region', 'variable', 'unit')
GENER = 'Secondary Energy|Electricity'
CAP = 'Capacity|Electricity'
ADD = 'Capacity Additions|Electricity'
TECH = ('Solar', 'Solar|PV', 'Solar|CSP', 'Wind', 'Wind|Onshore', 'Wind|Offshore')
RELEVANT = {GENER, f'{GENER}|Wind and Solar'} | {
    f'{prefix}|{technology}' for prefix in (GENER, CAP, ADD) for technology in TECH
}
DATA_FIELDS = (*BASE, 'year', 'value', 'source_file', 'source_sheet', 'source_row',
               'source_value', 'observation')
CATALOG_FIELDS = ('cge', 'model', 'scenario', 'generation_status', 'years',
                  'exported_regions', 'generation_regions', 'capacity_series', 'source_files',
                  'native_regions')
MISSING = {'', 'na', 'n/a', 'nan', '#n/a'}


def region_scope(cge, region):
    """The known overlapping report rows are kept for checks, outside the physical sets."""
    if region.casefold() == 'world' or region.startswith('Bloc|'):
        return 'aggregate'
    if cge == 'NEMESIS-World' and region in {
        'EU', 'USA', 'China', 'Rest of Asia', 'Rest of BRICS', 'Rest of OECD', 'RoW'
    }:
        return 'aggregate'
    if cge == 'GEMINI-E3' and region in {f'CO{i}' for i in range(1, 7)}:
        return 'aggregate'
    return 'native'


def source_tables(path):
    if path.suffix.casefold() == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as source:
            reader = csv.reader(source)
            yield '', next(reader), reader
        return

    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in book:
            rows = sheet.values
            headers = next(rows, ())
            yield sheet.title, headers, rows
    finally:
        book.close()


def header_year(value):
    s = str(value).strip()
    return int(s) if len(s) == 4 and s.isdecimal() else None


def raw_series(headers, rows):
    header = {str(value).strip().lower(): i for i, value in enumerate(headers)}
    if not all(name in header for name in BASE):
        return
    years = [(i, year) for i, value in enumerate(headers)
             if (year := header_year(value)) is not None]
    if not years and not {'year', 'value'} <= header.keys():
        return
    for row_number, row in enumerate(rows, 2):
        keys = tuple(str(row[header[name]] or '').strip() for name in BASE)
        if not all(keys[:3]) or not keys[3]:
            continue
        cells = ((int(row[header['year']]), row[header['value']]),) if not years else (
            (year, row[i]) for i, year in years
        )
        yield keys, cells, row_number


def number(cell):
    if cell is None or str(cell).strip().lower() in MISSING:
        return None
    value = Decimal(str(cell).strip().replace(',', '.'))
    if not value.is_finite():
        raise ValueError(f'Non-finite source value: {cell!r}')
    return value


def status(variables):
    pv, solar, on, off, wind, combined = (
        f'{GENER}|{name}' in variables for name in ('Solar|PV', 'Solar', 'Wind|Onshore',
                                                    'Wind|Offshore', 'Wind', 'Wind and Solar')
    )
    if pv and on and off:
        return 'native_pv_onshore_offshore'
    if (pv or solar) and (wind or (on and off)):
        return 'solar_wind_split_required'
    if combined:
        return 'wind_and_solar_only'
    if variables == {GENER}:
        return 'electricity_total_only'
    if variables:
        return 'insufficient_pv_wind'
    return 'no_relevant_generation'


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as target:
        writer = csv.writer(target, lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)


def import_model(cge, files, source_root, output):
    data = {}
    scenarios = defaultdict(lambda: {'regions': set(), 'years': set(), 'sources': set()})
    covered = defaultdict(lambda: defaultdict(set))
    for path in files:
        source = path.relative_to(source_root).as_posix()
        for sheet, headers, rows in source_tables(path):
            for keys, cells, row_number in raw_series(headers, rows):
                model, scenario, region, variable, unit = keys
                # The simulation grid does not depend on the CGE capacity references.
                is_capacity_reference = variable.startswith((CAP, ADD))
                if not is_capacity_reference:
                    meta = scenarios[model, scenario]
                    meta['regions'].add(region)
                    meta['sources'].add(source)
                native = region_scope(cge, region) == 'native'
                for year, cell in cells:
                    populated = cell is not None and str(cell).strip().lower() not in MISSING
                    if not is_capacity_reference and native and year >= 2025 and populated:
                        meta['years'].add(year)
                    if variable not in RELEVANT:
                        continue
                    value = number(cell)
                    key = (*keys, year)
                    if key in data:
                        previous = data[key][0]
                        if previous is not None and value is not None and previous != value:
                            raise ValueError(f'Conflicting values for {key} in {source}, {sheet}')
                        if previous is not None or value is None:
                            continue
                    data[key] = (value, source, sheet, row_number, cell,
                                 'reported' if value is not None else 'missing')
                    if year >= 2025 and native and value is not None:
                        covered[model, scenario][variable].add((region, year))
    if not scenarios:
        raise ValueError(f'{cge} contains no recognized IAMC scenario tables')
    folder = output / cge / 'input_data'
    reference = output / cge / 'reference_data'
    folder.mkdir(parents=True, exist_ok=True)
    reference.mkdir(parents=True, exist_ok=True)
    rows = sorted(data.items())
    for name, prefix in (('t42_generation', GENER), ('t42_capacity', CAP), ('t42_additions', ADD)):
        if prefix == ADD and not any(key[3].startswith(ADD) for key in data):
            continue
        parent = folder if prefix == GENER else reference
        write_csv(parent / f'{name}.csv', DATA_FIELDS,
                  ((*key, *row) for key, row in rows
                   if key[3].startswith(prefix) and region_scope(cge, key[2]) == 'native'))
    write_csv(reference / 't42_aggregates.csv', DATA_FIELDS,
              ((*key, *row) for key, row in rows if region_scope(cge, key[2]) == 'aggregate'))
    write_csv(folder / 'scenario_regions.csv', ('model', 'scenario', 'region', 'scope'),
              ((model, sc, region, region_scope(cge, region))
               for (model, sc), meta in sorted(scenarios.items()) for region in sorted(meta['regions'])))
    table = []
    for (model, sc), meta in sorted(scenarios.items()):
        variables = covered[model, sc]
        generation = {v: keys for v, keys in variables.items() if v.startswith(GENER)}
        generation_regions = {r for keys in generation.values() for r, _ in keys}
        table.append((cge, model, sc, status(set(generation)),
                      ' '.join(map(str, sorted(meta['years']))), len(meta['regions']),
                      len(generation_regions),
                      ' | '.join(v.removeprefix(f'{CAP}|') for v in sorted(variables) if v.startswith(CAP)),
                      ' | '.join(sorted(meta['sources'])),
                      sum(region_scope(cge, r) == 'native' for r in meta['regions'])))
    write_csv(folder / 'scenarios.csv', CATALOG_FIELDS, table)
    print(f'{cge}: {len(table)} scenarios, {len(data)} relevant source values', flush=True)
    return table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', type=Path, help='T4.2 source Runs directory')
    parser.add_argument('--output', type=Path, default=DEFAULT_WORKSPACE)
    args = parser.parse_args()
    catalog = []
    for cge, patterns in SOURCES.items():
        files = sorted({path for pattern in patterns for path in args.runs.glob(pattern)})
        if not files:
            parser.error(f'No source files found for {cge} in {args.runs}')
        catalog.extend(import_model(cge, files, args.runs, args.output))
    write_csv(args.output / 'scenarios.csv', CATALOG_FIELDS, catalog)


if __name__ == '__main__':
    main()
