"""Build the NEMESIS pilot inputs from independent IRENA and JRC sources.

These proxies exercise the workflow. See DATA_REQUIREMENTS.md for their limitations.
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from import_t42 import write_csv
from prepare_case import TECHNOLOGIES, records
from workspace import add_workspace_argument

JRC = 'https://publications.jrc.ec.europa.eu/repository/handle/JRC119941'
IRENA_CF = 'https://www.irena.org/-/media/Files/IRENA/Agency/Publication/2026/Jul/IRENA_TEC_RPGC_2025_Executive_summary_2026.pdf#page=6'
FACTORS = {'PV': .16, 'Wind onshore': .36, 'Wind offshore': .41}
# A fixed JRC 2018 BOM with vintage-dependent market shares for the pilot.
WIND = {
    'DD-PMSG': {'Nd': 180, 'Pr': 35, 'Dy': 17, 'Tb': 7, 'Cu': 3000},
    'GB-PMSG': {'Nd': 51, 'Pr': 4, 'Dy': 6, 'Tb': 1, 'Cu': 950},
    'GB-DFIG': {'Nd': 12, 'Pr': 0, 'Dy': 2, 'Tb': 0, 'Cu': 1400},
}
PV = {
    'c-Si': {'Si': 4000, 'Ag': 20},
    'CdTe': {'Cd': 50, 'Te': 52},
    'CIGS': {'Cu': 22, 'In': 15, 'Ga': 4, 'Se': 35},
    'a-Si': {'Si': 150, 'Ge': 48},
}
PV_SHARES = {
    'c-Si': (.954, .90), 'CdTe': (.024, .045), 'CIGS': (.019, .045), 'a-Si': (.003, .01),
}


def pilot_mix(technology, year):
    w = min(1, max(0, (year - 2018) / (2050 - 2018)))
    if technology == 'PV':
        return ({k: a + (b - a) * w for k, (a, b) in PV_SHARES.items()},
                f'JRC119941 §3.4 MDS, global 2018–2050 interpolation; {JRC}')
    # Diagnostic DD shares within the PM segment, pending actual regional vintages.
    start, end, dd = (.32, .50, .5) if technology == 'Wind onshore' else (.76, .70, .75)
    pm = start + (end - start) * w
    return ({'DD-PMSG': pm * dd, 'GB-PMSG': pm * (1 - dd), 'GB-DFIG': 1 - pm},
            f'JRC119941 §2.4 global PM totals 2018/MDS 2050; assumed DD fraction {dd:g} of PM; {JRC}')


def reconstruct_cohorts(capacity, mapping):
    """Approximate operating vintages from country stocks, preserving source gaps."""
    regions = {r['iso3']: r['region'] for r in records(mapping)}
    regions['XKX'] = 'WE'  # NEMESIS-World reference documentation §1.2
    by_country = defaultdict(dict)
    for row in records(capacity):
        key = row['iso3'], row['technology']
        by_country[key][int(row['year'])] = float(row['capacity_MW']) if row['capacity_MW'] else None
    regional = defaultdict(float)
    for (country, tech), history in by_country.items():
        region = regions[country]
        previous, cohorts = 0, {}
        for year in range(2016, 2026):
            reported = history[year]
            if reported is None:
                # The last reported value is carried across a blank, if any.
                continue
            change = reported - previous
            if change > 0:
                cohorts[year] = change
            else:
                remaining = -change
                for vintage, capacity_mw in cohorts.items():
                    deduction = min(remaining, capacity_mw)
                    cohorts[vintage] -= deduction
                    remaining -= deduction
            previous = reported
        for vintage, capacity_mw in cohorts.items():
            regional[region, tech, vintage] += capacity_mw
    return regional


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capacity', type=Path, help='Local IRENA 2016–2025 capacity extract')
    parser.add_argument('--case', type=Path, action='append', required=True,
                        help='Prepared NEMESIS case (repeat for common diagnostic opening stock)')
    parser.add_argument('--diagnostic-opening-bridge', action='store_true',
                        help='Explicitly bridge the opening feasibility gap using P and external load factors')
    parser.add_argument('--output', type=Path, required=True)
    add_workspace_argument(parser)
    args = parser.parse_args()
    local = args.workspace / 'NEMESIS-World' / 'input_data'
    capacity = args.capacity or local / 'diagnostic' / 'irena_capacity_2016_2025.csv'
    observed = reconstruct_cohorts(capacity, local / 'region_mapping_candidate.csv')
    generation = {}
    for path in args.case:
        case = json.loads((path / 'case.json').read_text(encoding='utf-8'))
        if case['cge'] != 'NEMESIS-World' or case['period_years'] != list(range(2025, 2051, 5)):
            parser.error('These diagnostic inputs apply to the NEMESIS 2025–2050 grid')
        generation[case['scenario']] = {
            (r['region_Name'], r['sector_Name']): float(r['values'])
            for r in records(path / 'P.csv') if r['period_Name'] == '2025'
        }
    pairs = sorted(next(iter(generation.values())))
    if any(set(values) != set(pairs) for values in generation.values()):
        raise ValueError('The selected scenarios have different opening grids')
    cols = ('region', 'technology')
    args.output.mkdir(parents=True, exist_ok=True)
    tables = {}
    initial, factors, mix, bom, opening_checks = [], [], [], [], []
    for region, technology in pairs:
        key = region, technology
        cf = FACTORS[technology]
        total = sum(observed[*key, vintage] for vintage in range(2016, 2026))
        demand = {sc: p[key] * 1000 / (8760 * cf) for sc, p in generation.items()}
        bridge = max(max(demand.values()) - total, 0) if args.diagnostic_opening_bridge else 0
        for scenario, p in generation.items():
            required = demand[scenario]
            opening_checks.append((scenario, *key, p[key], cf, total, required, max(required - total, 0), bridge))
        for vintage in range(2016, 2026):
            value = observed[*key, vintage]
            source = f'{capacity.name}; IRENA 2016–2025 net stock changes and WP2/T3.2 mapping'
            supplement = bridge if vintage == 2025 else 0
            if supplement:
                source += '; includes synthetic opening bridge from max 2025 P and IRENA load factor'
            if value or vintage == 2025:
                initial.append((*key, 2025, vintage, value + supplement, source, value, supplement))
        for year in range(2025, 2051, 5):
            factors.append((*key, year, 0, cf,
                            f'IRENA RPGC 2025 Figure S1 global mean used as pilot upper bound; min 0; {IRENA_CF}'))
        for vintage in [*range(2016, 2026), *range(2030, 2051, 5)]:
            shares, source = pilot_mix(technology, vintage)
            mix.extend((*key, vintage, design, share, source) for design, share in shares.items())
    for technology in TECHNOLOGIES:
        designs = PV if technology == 'PV' else WIND
        materials = sorted({material for row in designs.values() for material in row})
        for design, coefficients in designs.items():
            for material in materials:
                component = 'PV cell' if technology == 'PV' else 'turbine including internal fixtures'
                basis = 'MWp DC (assumed 1:1 with T4.2 MW for pilot)' if technology == 'PV' else 'turbine nameplate MW'
                src = f"JRC119941 Table {4 if technology == 'PV' else 2}; 2018, absent constituent modelled as 0; {JRC}"
                bom.append((technology, design, 2016, 2050, component, material,
                            coefficients.get(material, 0), basis, src))
            if technology == 'PV':
                bom.append((technology, design, 2016, 2050, 'structural and electrical', 'Cu', 4600, basis,
                            f'JRC119941 §3.5 and table 4; 4.6 t/MW for all designs in 2018; {JRC}'))
    tables['initial_stock'] = ((*cols, 'base_year', 'commissioning_year', 'operating_capacity_MW', 'source',
                                'irena_cohort_proxy_MW', 'diagnostic_bridge_MW'), initial)
    tables['opening_check'] = (('scenario', *cols, 'P_GWh_per_year', 'av_max', 'irena_stock_proxy_MW',
                                'required_MW', 'observed_proxy_shortfall_MW', 'common_diagnostic_bridge_MW'),
                               opening_checks)
    tables['load_factors'] = ((*cols, 'year', 'av_min', 'av_max', 'source'), factors)
    tables['technology_mix'] = ((*cols, 'commissioning_year', 'design', 'share_of_new_capacity', 'source'), mix)
    tables['material_intensity'] = (('technology', 'design', 'vintage_from', 'vintage_to', 'component',
                                    'material', 'kg_per_MW', 'capacity_basis', 'source'), bom)
    tables['lifetime'] = (('technology', 'mean_lifetime_years', 'weibull_shape', 'source'), [
        (t, 30 if t == 'Wind offshore' else 25, 4,
         f"JRC119941 §{3.3 if t == 'PV' else 2.3} MDS lifetime; shape 4 from concept renewable class; {JRC}")
        for t in TECHNOLOGIES
    ])
    for name, (fields, rows) in tables.items():
        write_csv(args.output / f'{name}.csv', fields, rows)


if __name__ == '__main__':
    main()
