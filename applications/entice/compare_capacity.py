"""Compare completed DYNERIO results with CGE capacity exports, ex post."""

import argparse
import json
from pathlib import Path

from import_t42 import CAP, DATA_FIELDS, SOURCES, write_csv
from prepare_case import TECHNOLOGIES, records, scenario_records
from workspace import DEFAULT_WORKSPACE, add_workspace_argument


def compare(results, output, workspace=DEFAULT_WORKSPACE):
    case = json.loads((results / 'run.json').read_text(encoding='utf-8'))
    if case['status'] != 'optimal' or case['cge'] not in SOURCES:
        raise ValueError('Expected solved T3.5 case results')
    solved = records(results / 'capstock.csv')
    folder = workspace / case['cge'] / 'reference_data'
    observed = scenario_records(folder / 't42_capacity.csv', case)
    tech_by_var = {f'{CAP}|{var}': tech for tech, var in TECHNOLOGIES.items()}
    reference = {}
    for row in observed:
        if row['variable'] in tech_by_var and row['observation'] == 'reported':
            key = row['region'], tech_by_var[row['variable']], int(row['year'])
            if key in reference:
                raise ValueError(f'Duplicate CGE capacity for {key}')
            reference[key] = row

    output.mkdir(parents=True, exist_ok=True)
    for f, name in (('t42_capacity.csv', 'capacity_reference'), ('t42_additions.csv', 'additions_reference'),
                    ('t42_aggregates.csv', 'aggregate_reference')):
        path = folder / f
        if path.exists():
            rows = scenario_records(path, case)
            write_csv(output / f'{name}.csv', DATA_FIELDS, ((r[field] for field in DATA_FIELDS) for r in rows))

    def comparisons():
        for row in solved:
            key = row['region'], row['technology'], int(row['year'])
            operating = float(row['operating_MW'])
            original = reference.get(key)
            if original is None:
                yield (*key, operating, '', '', 'missing', '', '', '')
                continue
            observed_mw = float(original['value']) * {'GW': 1000, 'MW': 1}[original['unit']]
            yield (*key, operating, observed_mw, operating - observed_mw, 'reported',
                   original['source_file'], original['source_sheet'], original['source_row'])

    write_csv(output / 'capacity_comparison.csv',
              ('region', 'technology', 'year', 'dynerio_operating_MW', 't42_reference_MW', 'difference_MW',
               'reference_observation', 'source_file', 'source_sheet', 'source_row'), comparisons())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    add_workspace_argument(parser)
    args = parser.parse_args()
    compare(args.results, args.output, args.workspace)


if __name__ == '__main__':
    main()
