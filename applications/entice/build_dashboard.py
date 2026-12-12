"""Rebuild the T3.5 SQLite database and its standalone comparison dashboard."""

import argparse
import hashlib
import json
import math
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from import_t42 import ADD, CAP, GENER
from prepare_case import ELECTRICITY_UNITS, records
from workspace import add_workspace_argument

DASHBOARD = Path(__file__).with_name('dashboard')
CGE_METRICS = {
    GENER: ('cge_generation', 'GWh/yr', ELECTRICITY_UNITS),
    CAP: ('cge_capacity', 'MW', {'GW': 1000, 'MW': 1}),
    ADD: ('cge_additions', 'MW/yr', {'GW/yr': 1000, 'MW/yr': 1}),
}
TECHNOLOGY_LABELS = {
    'Electricity': 'Electricity total',
    'Solar|PV': 'PV',
    'Solar|CSP': 'CSP',
    'Wind|Onshore': 'Wind onshore',
    'Wind|Offshore': 'Wind offshore',
}
CALIBRATION_TABLES = {
    'initial_stock.csv': ('calibration_stock', (
        'region', 'technology', 'base_year', 'commissioning_year', 'operating_capacity_MW', 'source',
        'irena_cohort_proxy_MW', 'diagnostic_bridge_MW',
    )),
    'lifetime.csv': ('calibration_lifetime', ('technology', 'mean_lifetime_years', 'weibull_shape', 'source')),
    'load_factors.csv': ('calibration_load_factors', ('region', 'technology', 'year', 'av_min', 'av_max', 'source')),
    'utilization_basis.csv': ('calibration_utilization_basis', (
        'region', 'technology', 'nominal_load_factor', 'basis', 'source', 'historical_load_factor',
        'paired_capacity_hours_share', 'usable_years', 'matched_generation_GWh', 'matched_capacity_MWh',
        'opening_stock_MW', 'opening_anchor_GWh_per_year',
    )),
    'technology_mix.csv': ('calibration_technology_mix', (
        'region', 'technology', 'commissioning_year', 'design', 'share_of_new_capacity', 'source',
    )),
    'material_intensity.csv': ('calibration_bom', (
        'technology', 'design', 'vintage_from', 'vintage_to', 'component', 'material', 'kg_per_MW',
        'capacity_basis', 'source',
    )),
    'irena_capacity_2016_2025.csv': ('calibration_irena_capacity', (
        'technology', 'iso3', 'year', 'country_label', 'capacity_MW', 'irena_flag', 'source_pdf_page', 'source',
    )),
}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def register(db, workspace, path):
    key = path.relative_to(workspace).as_posix()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    db.execute('INSERT OR IGNORE INTO import_files VALUES (?, ?)', (key, digest))
    return key


def imported_rows(db, workspace, path):
    register(db, workspace, path)
    return records(path)


def read_metadata(db, workspace, path):
    register(db, workspace, path)
    data = path.read_text(encoding='utf-8')
    return json.loads(data), data


def import_cases(db, workspace):
    catalog = imported_rows(db, workspace, workspace / 'scenarios.csv')
    keys = {}
    for row in catalog:
        case = row['cge'], row['model'], row['scenario']
        case_id = db.execute(
            'INSERT INTO cases VALUES (NULL, ?, ?, ?, ?, ?, ?)',
            (*case, row['generation_status'], int(row['native_regions']), row['source_files']),
        ).lastrowid
        keys[case] = case_id
        years = list(map(int, row['years'].split()))
        db.executemany('INSERT INTO case_years VALUES (?, ?, ?)',
                       ((case_id, year, year - years[i - 1] if i else None)
                        for i, year in enumerate(years)))
    for code in sorted({key[0] for key in keys}):
        rows = imported_rows(db, workspace, workspace / code / 'input_data/scenario_regions.csv')
        db.executemany('INSERT INTO case_regions VALUES (?, ?, ?)',
                       ((keys[code, row['model'], row['scenario']], row['region'], row['scope']) for row in rows))
    return keys


def import_crosswalks(db, workspace):
    family_rows = imported_rows(db, workspace, workspace / 'dashboard/scenario_crosswalk.csv')
    families = sorted({(r['family'], r['label'], int(r['display_order'])) for r in family_rows})
    db.executemany('INSERT INTO scenario_families VALUES (?, ?, ?)', families)
    for row in family_rows:
        cases = db.execute('SELECT id FROM cases WHERE model_code = ? AND scenario_name = ?',
                           (row['model_code'], row['scenario'])).fetchall()
        if len(cases) != 1:
            raise ValueError(f'Unresolved original scenario: {row["model_code"]} / {row["scenario"]}')
        db.execute('INSERT INTO case_scenario_families VALUES (?, ?, ?, ?)',
                   (cases[0][0], row['family'], row['source'], row['mapping_basis']))

    geo_rows = imported_rows(db, workspace, workspace / 'dashboard/geography_crosswalk.csv')
    areas = sorted({(r['area'], r['label'], r['group'], int(r['display_order'])) for r in geo_rows})
    db.executemany('INSERT INTO comparison_areas VALUES (?, ?, ?, ?)', areas)
    db.executemany('INSERT INTO comparison_area_members VALUES (?, ?, ?, ?, ?)',
                   ((r['area'], r['model_code'], r['source_region'], r['quality'], r['source'])
                    for r in geo_rows))


def cge_row(keys, code, path, row):
    var = row['variable']
    stem = '|'.join(var.split('|')[:2])
    metric, unit, factors = CGE_METRICS[stem]
    native_label = var.removeprefix(stem + '|') if stem != var else 'Electricity'
    tech = TECHNOLOGY_LABELS.get(native_label, native_label)
    original_number = float(row['value']) if row['value'] else None
    canonical_number = original_number * factors[row['unit']] if original_number is not None else None
    if canonical_number is not None and not math.isfinite(canonical_number):
        raise ValueError(f'Invalid observation in {path} at {row}')
    return (
        keys[code, row['model'], row['scenario']], row['region'], int(row['year']), var,
        row['unit'], row['source_value'], original_number, row['observation'], metric, tech, unit,
        canonical_number, row['source_file'], row['source_sheet'], int(row['source_row']), path,
    )


def import_cge(db, workspace, keys):
    for code in sorted({key[0] for key in keys}):
        model = workspace / code
        paths = [model / 'input_data/t42_generation.csv', model / 'reference_data/t42_capacity.csv',
                 model / 'reference_data/t42_aggregates.csv']
        paths.extend(sorted((model / 'reference_data').glob('t42_additions.csv')))
        for path in paths:
            import_path = register(db, workspace, path)
            db.executemany(
                'INSERT INTO cge_observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (cge_row(keys, code, import_path, row) for row in records(path)),
            )


def import_calibrations(db, workspace, keys):
    optional = {'irena_cohort_proxy_MW', 'diagnostic_bridge_MW', 'capacity_MW', 'historical_load_factor'}
    result = {}
    for code in sorted({key[0] for key in keys}):
        inputs = workspace / code / 'input_data'
        mapping = inputs / 'region_mapping_candidate.csv'
        if mapping.exists():
            db.executemany('INSERT INTO region_mapping_candidates VALUES (?, ?, ?, ?, ?)',
                           ((code, r['iso3'], r['country'], r['region'], r['source'])
                            for r in imported_rows(db, workspace, mapping)))
        irena_history = inputs / 'irena_2021_2024_for_utilization.csv'
        if irena_history.exists():
            db.executemany(
                'INSERT INTO irena_utilization_observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                ((code, r['indicator'], r['technology'], r['iso3'], int(r['year']), r['country_label'],
                  float(r['value']) if r['value'] else None, r['irena_flag'], int(r['source_pdf_page']), r['source'])
                 for r in imported_rows(db, workspace, irena_history)),
            )
        for folder in sorted(path.parent for path in inputs.glob('*/initial_stock.csv')):
            calibration_id = db.execute(
                'INSERT INTO calibrations VALUES (NULL, ?, ?, ?)',
                (code, folder.name, folder.relative_to(workspace).as_posix()),
            ).lastrowid
            result[code, folder.name] = calibration_id
            for filename, (table, fields) in CALIBRATION_TABLES.items():
                path = folder / filename
                if path.exists():
                    # The column affinities in schema.sql parse the source CSV's numeric strings.
                    marks = ', '.join('?' for _ in range(len(fields) + 1))
                    db.executemany(
                        f'INSERT INTO {table} VALUES ({marks})',
                        ((calibration_id, *(r.get(f) or None if f in optional else r[f] for f in fields))
                         for r in imported_rows(db, workspace, path)),
                    )
    return result


def import_prepared_and_runs(db, workspace, keys, calibrations):
    for code in sorted({key[0] for key in keys}):
        for path in sorted((workspace / code / 'cases').glob('*/case.json')):
            folder = path.parent
            case, metadata = read_metadata(db, workspace, path)
            case_id = keys[case['cge'], case['model'], case['scenario']]
            prepared_id = db.execute('INSERT INTO prepared_cases VALUES (NULL, ?, ?, ?)',
                                     (case_id, folder.relative_to(workspace).as_posix(), metadata)).lastrowid
            raw_p = imported_rows(db, workspace, folder / 'P.csv')
            p = {(r['region_Name'], r['sector_Name'], int(r['period_Name'])): float(r['values'])
                 for r in raw_p}
            provenance = imported_rows(db, workspace, folder / 'generation_provenance.csv')
            observed_keys = set()
            rows = []
            for row in provenance:
                key = row['region'], row['technology'], int(row['year'])
                value = p[key]
                if not math.isclose(value, float(row['generation_GWh_per_year']), rel_tol=1e-12):
                    raise ValueError(f'P and provenance differ in {folder} for {key}')
                rows.append((prepared_id, *key, value, compact(row)))
                observed_keys.add(key)
            if set(p) != observed_keys or len(raw_p) != len(p):
                raise ValueError(f'P and provenance cover different coordinates in {folder}')
            db.executemany('INSERT INTO prepared_generation VALUES (?, ?, ?, ?, ?, ?)', rows)
            for meta in sorted(folder.glob('*/run.json')):
                import_run(db, workspace, prepared_id, case, meta, calibrations)


def import_run(db, workspace, prepared_id, case, meta, calibrations):
    run, metadata = read_metadata(db, workspace, meta)
    for field in ('cge', 'model', 'scenario', 'case_variant'):
        if run.get(field) != case.get(field):
            raise ValueError(f'Solve/case mismatch in {meta}')
    folder = meta.parent
    kind = 'diagnostic' if run['calibration'] == 'diagnostic' or folder.name == 'diagnostic' else 'unspecified'
    run_id = db.execute(
        'INSERT INTO dynerio_runs VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?)',
        (prepared_id, folder.relative_to(workspace).as_posix(), run['solver'], run['status'],
         run['calibration'], kind, metadata, calibrations.get((case['cge'], run['calibration']))),
    ).lastrowid
    db.executemany(
        'INSERT INTO capstock VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ((run_id, r['region'], r['technology'], int(r['year']), float(r['P_GWh_per_year']),
          float(r['operating_MW']), float(r['new_MW']), float(r['retired_MW']),
          float(r['realized_load_factor']) if r['realized_load_factor'] else None,
          float(r['av_min_original']), float(r['av_min_applied']), r['min_adjustment'] or None,
          float(r['av_max'])) for r in imported_rows(db, workspace, folder / 'capstock.csv')),
    )
    db.executemany(
        'INSERT INTO capstock_cohorts VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        ((run_id, r['region'], r['technology'], int(r['year']), int(r['commissioning_year']),
          float(r['operating_MW']), float(r['new_MW']), float(r['retired_MW']))
         for r in imported_rows(db, workspace, folder / 'capstock_by_vintage.csv')),
    )
    db.executemany(
        'INSERT INTO material_flows VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        ((run_id, r['region'], r['technology'], int(r['year']), r['material'],
          float(r['in_use_t']), float(r['new_t']), float(r['end_of_life_t']))
         for r in imported_rows(db, workspace, folder / 'dyner.csv')),
    )
    db.executemany(
        'INSERT INTO effective_bom VALUES (?, ?, ?, ?, ?, ?)',
        ((run_id, r['region'], r['technology'], int(r['commissioning_year']), r['material'],
          float(r['kg_per_MW'])) for r in imported_rows(db, workspace, folder / 'effective_bom.csv')),
    )
    comparison = folder / 'comparison/capacity_comparison.csv'
    if comparison.exists():
        verify_comparison(db, run_id, imported_rows(db, workspace, comparison))


def verify_comparison(db, run_id, exported):
    stored = {(r[0], r[1], r[2]): r[3:]
              for r in db.execute('SELECT region, technology, year, cge_capacity_mw, difference_mw, '
                                  'reference_observation FROM capacity_comparison WHERE run_id = ?', (run_id,))}
    for row in exported:
        key = row['region'], row['technology'], int(row['year'])
        value, diff, status = stored.pop(key)
        expected = tuple(float(row[f]) if row[f] else None for f in ('t42_reference_MW', 'difference_MW'))
        if (value, diff, status) != (*expected, row['reference_observation']):
            raise ValueError(f'Capacity comparison mismatch for run {run_id}, {key}')
    if stored:
        raise ValueError(f'Capacity comparison does not cover run {run_id}')


def import_opening_checks(db, workspace, keys):
    for code in sorted({key[0] for key in keys}):
        for path in sorted((workspace / code / 'input_data').glob('*/opening_check.csv')):
            by_scenario = {key[2]: case_id for key, case_id in keys.items() if key[0] == code}
            db.executemany(
                'INSERT INTO opening_diagnostics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                ((by_scenario[r['scenario']], r['region'], r['technology'], float(r['P_GWh_per_year']),
                  float(r['av_max']), float(r['irena_stock_proxy_MW']), float(r['required_MW']),
                  float(r['observed_proxy_shortfall_MW']), float(r['common_diagnostic_bridge_MW']))
                 for r in imported_rows(db, workspace, path)),
            )


def validate_database(db):
    if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('SQLite integrity check failed')
    duplicate = db.execute(
        'SELECT case_id, region, metric, technology, material, dataset_id, year FROM chart_points '
        'GROUP BY case_id, region, metric, technology, material, dataset_id, year HAVING COUNT(*) > 1 LIMIT 1',
    ).fetchone()
    if duplicate:
        raise ValueError(f'Duplicate plotting coordinate {duplicate}')
    unmatched_p = db.execute(
        'SELECT k.run_id, k.region, k.technology, k.year FROM capstock k '
        'JOIN dynerio_runs d ON d.id = k.run_id '
        'LEFT JOIN prepared_generation p ON p.prepared_id=d.prepared_id AND p.region=k.region '
        'AND p.technology=k.technology AND p.year=k.year '
        'WHERE p.generation_gwh_year IS NULL OR abs(k.p_gwh_year - p.generation_gwh_year) > 1e-8 LIMIT 1',
    ).fetchone()
    if unmatched_p:
        raise ValueError(f'Unmatched P for installed capacity at {unmatched_p}')
    bad_scope = db.execute(
        "SELECT c.id FROM cases c LEFT JOIN case_regions r ON c.id = r.case_id AND r.scope = 'native' "
        'GROUP BY c.id HAVING COUNT(r.region) != c.native_region_count LIMIT 1',
    ).fetchone()
    if bad_scope:
        raise ValueError(f'Native region count differs from the catalog for case {bad_scope[0]}')
    ambiguous_family = db.execute(
        'SELECT c.model_code, f.family_code FROM cases c JOIN case_scenario_families f ON c.id=f.case_id '
        'GROUP BY c.model_code, f.family_code HAVING COUNT(*) > 1 LIMIT 1',
    ).fetchone()
    if ambiguous_family:
        raise ValueError(f'Multiple model cases map to the same T4.2 scenario: {ambiguous_family}')
    bad_member = db.execute(
        'SELECT m.model_code, m.area_code, m.source_region FROM comparison_area_members m '
        'LEFT JOIN cases c USING (model_code) '
        'LEFT JOIN case_regions r ON r.case_id=c.id AND r.region=m.source_region AND r.scope=\'native\' '
        'WHERE r.region IS NULL LIMIT 1',
    ).fetchone()
    if bad_member:
        raise ValueError(f'Area crosswalk must use native regions present in each model case: {bad_member}')
    mixed_quality = db.execute(
        'SELECT area_code, model_code FROM comparison_area_members GROUP BY area_code, model_code '
        'HAVING COUNT(DISTINCT quality) > 1 LIMIT 1',
    ).fetchone()
    if mixed_quality:
        raise ValueError(f'Mixed quality within one geographic aggregation: {mixed_quality}')


def chart_payload(db):
    db.row_factory = sqlite3.Row
    cases = {str(r['id']): dict(r) for r in db.execute(
        'SELECT c.id, c.model_code AS model, c.scenario_name AS scenario, c.generation_status AS status, '
        'c.native_region_count AS n, f.family_code AS family, f.mapping_basis AS scenario_basis '
        'FROM cases c LEFT JOIN case_scenario_families f ON f.case_id=c.id '
        'ORDER BY c.model_code, c.scenario_name'
    )}
    families = [dict(r) for r in db.execute('SELECT * FROM scenario_families ORDER BY display_order')]
    areas = {r['code']: {**dict(r), 'models': {}} for r in
             db.execute('SELECT * FROM comparison_areas ORDER BY display_order')}
    for r in db.execute('SELECT * FROM comparison_area_members ORDER BY source_region'):
        models = areas[r['area_code']]['models']
        member = models.setdefault(r['model_code'], {'quality': r['quality'], 'regions': []})
        member['regions'].append(r['source_region'])
    for row in db.execute('SELECT case_id, year FROM case_years ORDER BY year'):
        cases[str(row['case_id'])].setdefault('years', []).append(row['year'])
    for row in db.execute('SELECT case_id, region, scope FROM case_regions ORDER BY region'):
        cases[str(row['case_id'])].setdefault(row['scope'], []).append(row['region'])
    prepared_variants = {
        row['id']: json.loads(row['metadata_json']).get('case_variant', 'original')
        for row in db.execute('SELECT id, metadata_json FROM prepared_cases')
    }
    named_runs = {
        row['id']: [row['result_kind'], row['path'], prepared_variants[row['prepared_id']]]
        for row in db.execute("SELECT id, result_kind, path, prepared_id FROM dynerio_runs WHERE status = 'optimal'")
    }
    curves = {}
    for row in db.execute(
        'SELECT p.*, r.scope FROM chart_points p JOIN case_regions r USING (case_id, region) '
        'ORDER BY p.case_id, p.metric, p.technology, p.material, p.dataset_id, p.region, p.year'
    ):
        case, region, measure, tech, material, dataset, year, value, weight, scope = tuple(row)
        if measure not in {'cge_generation', 'cge_additions', 'cge_capacity', 'prepared_p'} and dataset not in named_runs:
            continue
        key = case, measure, tech, material, dataset
        region_series = curves.setdefault(key, {})
        region_series.setdefault(region, {})[year] = None if weight == 0 else value
        if scope == 'native':
            aggregate = region_series.setdefault('@native', {}).setdefault(year, [0, 0, 0])
            if value is not None:
                aggregate[0] += value if weight is None else value * weight
                aggregate[1] += 1
                aggregate[2] += 0 if weight is None else weight
    mapped_regions = {}
    for row in db.execute('SELECT * FROM comparison_area_points ORDER BY year'):
        case, area, measure, tech, material, dataset, year, value, count, _, _ = tuple(row)
        key = case, measure, tech, material, dataset
        if key in curves:
            mapped_regions.setdefault(key, {}).setdefault(area, {})[year] = (value, count)
    packed = {}
    for (case, measure, tech, material, dataset), regions in curves.items():
        n = cases[str(case)]['n']
        years = cases[str(case)]['years']
        native = regions.pop('@native', {})
        points = {
            region: [[year, values.get(year)] for year in years] for region, values in regions.items()
        }
        if native:
            totals = []
            for year in years:
                value, count, weight = native.get(year, (None, 0, 0))
                if measure == 'load_factor':
                    value = value / weight if weight else None
                totals.append([year, value if count == n else None, count, n])
            points['@native'] = totals
        for area, values in mapped_regions.get((case, measure, tech, material, dataset), {}).items():
            members = areas[area]['models'][cases[str(case)]['model']]['regions']
            points['@area:' + area] = [[year, *values.get(year, (None, 0)), len(members)] for year in years]
        packed.setdefault(str(case), []).append([measure, tech, material, dataset, points])
    return {'cases': cases, 'families': families, 'areas': areas, 'runs': named_runs,
            'prepared_variants': prepared_variants, 'curves': packed}


def build(destination, workspace):
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.build-', dir=destination) as folder:
        temporary = Path(folder)
        database = temporary / 'entice_t35.db'
        html = temporary / 'legacy-index.html'
        with sqlite3.connect(database) as db:
            db.executescript((DASHBOARD / 'schema.sql').read_text(encoding='utf-8'))
            keys = import_cases(db, workspace)
            import_crosswalks(db, workspace)
            import_cge(db, workspace, keys)
            calibrations = import_calibrations(db, workspace, keys)
            import_prepared_and_runs(db, workspace, keys, calibrations)
            import_opening_checks(db, workspace, keys)
            validate_database(db)
            payload = compact(chart_payload(db)).replace('<', '\\u003c')
            template = (DASHBOARD / 'template.html').read_text(encoding='utf-8')
            html.write_text(template.replace('/* DASHBOARD_DATA */', payload), encoding='utf-8')
        database.replace(destination / database.name)
        html.replace(destination / html.name)
    print(f'{len(keys)} scenario combinations imported into {destination / database.name}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Destination for the local SQLite database and snapshot')
    add_workspace_argument(parser)
    args = parser.parse_args()
    build(args.output or args.workspace / 'dashboard', args.workspace)
