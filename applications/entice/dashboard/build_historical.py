"""Build the standalone Reference dashboard from the two worksheets in the project Excel file."""

import argparse
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from openpyxl import load_workbook


DASHBOARD = Path(__file__).resolve().parent
SHEETS = {
    'Electricity generation': 'TWh/year',
    'Electricity capacity': 'GW',
}
FIRST_YEAR = 2016
LAST_YEAR = 2025
MARKER = '/* WORKBOOK_DATA */'


def load_data(workbook_path):
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    data = {}
    models = set()
    try:
        for sheet_name, expected_unit in SHEETS.items():
            rows = iter(workbook[sheet_name].values)
            header = next(rows)
            columns = {h: i for i, h in enumerate(header)}
            year_positions = [(y, i) for y, i in columns.items()
                              if type(y) is int and FIRST_YEAR <= y <= LAST_YEAR]
            measurement = {}
            for row in rows:
                dataset = row[columns['Dataset']]
                model = row[columns['Model']]
                if dataset == 'T4.2':
                    models.add(model)
                    if row[columns['Scenario family']] != 'Reference':
                        continue
                elif dataset != 'Historical reference':
                    continue
                geography = row[columns['Comparison region']]
                technology = row[columns['Technology']]
                if not geography or not technology:
                    continue
                if row[columns['Unit']] != expected_unit:
                    raise ValueError(f'Unexpected unit: {sheet_name}, {geography}, {model}')
                points = []
                for year, i in year_positions:
                    value = row[i]
                    if value is None:
                        continue
                    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                        raise ValueError(f'Invalid value: {sheet_name}, {model}, {geography}, {technology}, {year}')
                    points.append([year, value])
                if not points:
                    continue
                by_model = measurement.setdefault(geography, {}).setdefault(technology, {})
                if model in by_model:
                    raise ValueError(f'Multiple series for {sheet_name}, {geography}, {technology}, {model}')
                by_model[model] = {
                    'points': points,
                    'kind': dataset,
                    'scenario': row[columns['Original scenario']],
                    'region': row[columns['Original region']],
                    'scope': row[columns['Region scope']],
                    'coverage': row[columns['Technology coverage']],
                    'source': row[columns['Source']],
                }
            data[sheet_name] = measurement
    finally:
        workbook.close()
    return {'sheets': data, 'models': sorted(models), 'years': list(range(FIRST_YEAR, LAST_YEAR + 1)),
            'workbook': workbook_path.name}


def build(workbook_path, template_path, output_path):
    payload = load_data(workbook_path)
    template = template_path.read_text(encoding='utf-8')
    if template.count(MARKER) != 1:
        raise ValueError('The template must contain one workbook data marker')
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', '\\u003c')
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile('w', dir=output_path.parent, delete=False, encoding='utf-8') as stream:
        temporary = Path(stream.name)
        stream.write(template.replace(MARKER, encoded))
    try:
        temporary.chmod(0o644)
        temporary.replace(output_path)
    finally:
        temporary.unlink(missing_ok=True)
    print(f'{len(payload["models"])} model catalog entries. Wrote {output_path}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workbook', type=Path, required=True, help='Local comparison workbook with generation and capacity sheets')
    parser.add_argument('--template', type=Path, default=DASHBOARD / 'historical_template.html')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    build(args.workbook, args.template, args.output)
