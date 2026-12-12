PRAGMA foreign_keys = ON;

CREATE TABLE import_files (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE cases (
    id INTEGER PRIMARY KEY,
    model_code TEXT NOT NULL,
    model_name TEXT NOT NULL,
    scenario_name TEXT NOT NULL,
    generation_status TEXT NOT NULL,
    native_region_count INTEGER NOT NULL,
    source_files TEXT NOT NULL,
    UNIQUE (model_code, model_name, scenario_name)
);

CREATE TABLE case_years (
    case_id INTEGER REFERENCES cases,
    year INTEGER,
    interval_years INTEGER,
    PRIMARY KEY (case_id, year)
) WITHOUT ROWID;

CREATE TABLE case_regions (
    case_id INTEGER REFERENCES cases,
    region TEXT,
    scope TEXT NOT NULL CHECK (scope IN ('native', 'aggregate')),
    PRIMARY KEY (case_id, region)
) WITHOUT ROWID;

CREATE TABLE scenario_families (
    code TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    display_order INTEGER NOT NULL UNIQUE
) WITHOUT ROWID;

CREATE TABLE case_scenario_families (
    case_id INTEGER PRIMARY KEY REFERENCES cases,
    family_code TEXT NOT NULL REFERENCES scenario_families,
    source TEXT NOT NULL,
    mapping_basis TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE comparison_areas (
    code TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    area_group TEXT NOT NULL,
    display_order INTEGER NOT NULL UNIQUE
) WITHOUT ROWID;

CREATE TABLE comparison_area_members (
    area_code TEXT REFERENCES comparison_areas,
    model_code TEXT,
    source_region TEXT,
    quality TEXT NOT NULL CHECK (quality IN ('matched', 'proxy')),
    source TEXT NOT NULL,
    PRIMARY KEY (area_code, model_code, source_region)
) WITHOUT ROWID;

CREATE INDEX area_members_by_model_region ON comparison_area_members (model_code, source_region);

CREATE TABLE cge_observations (
    case_id INTEGER NOT NULL,
    region TEXT NOT NULL,
    year INTEGER NOT NULL,
    variable TEXT NOT NULL,
    unit_original TEXT NOT NULL,
    value_original TEXT NOT NULL,
    value_numeric_original REAL,
    observation TEXT NOT NULL CHECK (observation IN ('reported', 'missing')),
    metric TEXT NOT NULL,
    technology TEXT NOT NULL,
    unit_harmonized TEXT NOT NULL,
    value_harmonized REAL,
    source_file TEXT NOT NULL,
    source_sheet TEXT NOT NULL,
    source_row INTEGER NOT NULL,
    import_path TEXT NOT NULL REFERENCES import_files,
    PRIMARY KEY (case_id, region, year, variable, unit_original),
    FOREIGN KEY (case_id, region) REFERENCES case_regions,
    CHECK ((observation = 'reported' AND value_harmonized IS NOT NULL AND value_numeric_original IS NOT NULL)
        OR (observation = 'missing' AND value_harmonized IS NULL AND value_numeric_original IS NULL))
) WITHOUT ROWID;

CREATE TABLE prepared_cases (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases,
    path TEXT NOT NULL UNIQUE,
    metadata_json TEXT NOT NULL
);

CREATE TABLE prepared_generation (
    prepared_id INTEGER REFERENCES prepared_cases,
    region TEXT,
    technology TEXT,
    year INTEGER,
    generation_gwh_year REAL NOT NULL,
    provenance_json TEXT NOT NULL,
    PRIMARY KEY (prepared_id, region, technology, year)
) WITHOUT ROWID;

CREATE TABLE calibrations (
    id INTEGER PRIMARY KEY,
    model_code TEXT NOT NULL,
    name TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    UNIQUE (model_code, name)
);

CREATE TABLE calibration_stock (
    calibration_id INTEGER REFERENCES calibrations,
    region TEXT,
    technology TEXT,
    base_year INTEGER,
    commissioning_year INTEGER,
    operating_capacity_mw REAL NOT NULL,
    source TEXT NOT NULL,
    observed_proxy_mw REAL,
    bridge_mw REAL,
    PRIMARY KEY (calibration_id, region, technology, base_year, commissioning_year)
) WITHOUT ROWID;

CREATE TABLE calibration_lifetime (
    calibration_id INTEGER REFERENCES calibrations,
    technology TEXT,
    mean_lifetime_years REAL NOT NULL,
    weibull_shape REAL NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (calibration_id, technology)
) WITHOUT ROWID;

CREATE TABLE calibration_load_factors (
    calibration_id INTEGER REFERENCES calibrations,
    region TEXT,
    technology TEXT,
    year INTEGER,
    av_min REAL NOT NULL,
    av_max REAL NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (calibration_id, region, technology, year)
) WITHOUT ROWID;

CREATE TABLE calibration_utilization_basis (
    calibration_id INTEGER REFERENCES calibrations,
    region TEXT,
    technology TEXT,
    nominal_load_factor REAL NOT NULL,
    basis TEXT NOT NULL,
    source TEXT NOT NULL,
    historical_load_factor REAL,
    paired_capacity_hours_share REAL NOT NULL,
    usable_years TEXT NOT NULL,
    matched_generation_gwh REAL NOT NULL,
    matched_capacity_mwh REAL NOT NULL,
    opening_stock_mw REAL NOT NULL,
    opening_anchor_gwh_year REAL NOT NULL,
    PRIMARY KEY (calibration_id, region, technology)
) WITHOUT ROWID;

CREATE TABLE irena_utilization_observations (
    model_code TEXT,
    indicator TEXT,
    technology TEXT,
    iso3 TEXT,
    year INTEGER,
    country_label TEXT NOT NULL,
    value REAL,
    irena_flag TEXT NOT NULL,
    source_pdf_page INTEGER NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (model_code, indicator, technology, iso3, year)
) WITHOUT ROWID;

CREATE TABLE calibration_technology_mix (
    calibration_id INTEGER REFERENCES calibrations,
    region TEXT,
    technology TEXT,
    commissioning_year INTEGER,
    design TEXT,
    share REAL NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (calibration_id, region, technology, commissioning_year, design)
) WITHOUT ROWID;

CREATE TABLE calibration_bom (
    calibration_id INTEGER REFERENCES calibrations,
    technology TEXT,
    design TEXT,
    vintage_from INTEGER,
    vintage_to INTEGER,
    component TEXT,
    material TEXT,
    kg_per_mw REAL NOT NULL,
    capacity_basis TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (calibration_id, technology, design, vintage_from, vintage_to, component, material)
) WITHOUT ROWID;

CREATE TABLE calibration_irena_capacity (
    calibration_id INTEGER REFERENCES calibrations,
    technology TEXT,
    iso3 TEXT,
    year INTEGER,
    country_label TEXT NOT NULL,
    capacity_mw REAL,
    irena_flag TEXT NOT NULL,
    source_pdf_page INTEGER NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (calibration_id, technology, iso3, year)
) WITHOUT ROWID;

CREATE TABLE region_mapping_candidates (
    model_code TEXT,
    iso3 TEXT,
    country TEXT NOT NULL,
    region TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (model_code, iso3)
) WITHOUT ROWID;

CREATE TABLE dynerio_runs (
    id INTEGER PRIMARY KEY,
    prepared_id INTEGER NOT NULL REFERENCES prepared_cases,
    path TEXT NOT NULL UNIQUE,
    solver TEXT NOT NULL,
    status TEXT NOT NULL,
    calibration TEXT NOT NULL,
    result_kind TEXT NOT NULL CHECK (result_kind IN ('diagnostic', 'unspecified')),
    metadata_json TEXT NOT NULL,
    calibration_id INTEGER REFERENCES calibrations
);

CREATE TABLE capstock (
    run_id INTEGER REFERENCES dynerio_runs,
    region TEXT,
    technology TEXT,
    year INTEGER,
    p_gwh_year REAL NOT NULL,
    operating_mw REAL NOT NULL,
    new_mw_interval REAL NOT NULL,
    retired_mw_interval REAL NOT NULL,
    realized_load_factor REAL,
    av_min_requested REAL NOT NULL,
    av_min_applied REAL NOT NULL,
    min_adjustment TEXT,
    av_max REAL NOT NULL,
    PRIMARY KEY (run_id, region, technology, year)
) WITHOUT ROWID;

CREATE TABLE capstock_cohorts (
    run_id INTEGER,
    region TEXT,
    technology TEXT,
    year INTEGER,
    commissioning_year INTEGER,
    operating_mw REAL NOT NULL,
    new_mw_interval REAL NOT NULL,
    retired_mw_interval REAL NOT NULL,
    PRIMARY KEY (run_id, region, technology, year, commissioning_year),
    FOREIGN KEY (run_id, region, technology, year) REFERENCES capstock
) WITHOUT ROWID;

CREATE TABLE material_flows (
    run_id INTEGER,
    region TEXT,
    technology TEXT,
    year INTEGER,
    material TEXT,
    in_use_t REAL NOT NULL,
    new_t_interval REAL NOT NULL,
    end_of_life_t_interval REAL NOT NULL,
    PRIMARY KEY (run_id, region, technology, year, material),
    FOREIGN KEY (run_id, region, technology, year) REFERENCES capstock
) WITHOUT ROWID;

CREATE TABLE effective_bom (
    run_id INTEGER REFERENCES dynerio_runs,
    region TEXT,
    technology TEXT,
    commissioning_year INTEGER,
    material TEXT,
    kg_per_mw REAL NOT NULL,
    PRIMARY KEY (run_id, region, technology, commissioning_year, material)
) WITHOUT ROWID;

CREATE TABLE opening_diagnostics (
    case_id INTEGER REFERENCES cases,
    region TEXT,
    technology TEXT,
    p_gwh_year REAL NOT NULL,
    av_max REAL NOT NULL,
    irena_stock_proxy_mw REAL NOT NULL,
    required_mw REAL NOT NULL,
    observed_proxy_shortfall_mw REAL NOT NULL,
    common_diagnostic_bridge_mw REAL NOT NULL,
    PRIMARY KEY (case_id, region, technology),
    FOREIGN KEY (case_id, region) REFERENCES case_regions
) WITHOUT ROWID;

CREATE VIEW capacity_comparison AS
SELECT p.case_id, k.run_id, k.region, k.technology, k.year,
       k.operating_mw AS dynerio_operating_mw,
       c.value_harmonized AS cge_capacity_mw,
       k.operating_mw - c.value_harmonized AS difference_mw,
       CASE
         WHEN c.value_harmonized > 0
         THEN (k.operating_mw - c.value_harmonized) / c.value_harmonized
       END AS relative_difference,
       COALESCE(c.observation, 'missing') AS reference_observation,
       c.source_file, c.source_sheet, c.source_row
FROM capstock k
JOIN dynerio_runs u ON u.id = k.run_id
JOIN prepared_cases p ON p.id = u.prepared_id
LEFT JOIN cge_observations c
       ON c.case_id = p.case_id AND c.region = k.region AND c.year = k.year
      AND c.metric = 'cge_capacity' AND c.technology = k.technology;

CREATE VIEW chart_points AS
SELECT o.case_id, o.region, o.metric, o.technology, '' AS material,
       0 AS dataset_id, o.year, o.value_harmonized AS value, NULL AS aggregation_weight
FROM cge_observations o JOIN case_years y USING (case_id, year)
UNION ALL
SELECT p.case_id, g.region, 'prepared_p', g.technology, '', p.id, g.year, g.generation_gwh_year, NULL
FROM prepared_generation g JOIN prepared_cases p ON p.id = g.prepared_id
UNION ALL
SELECT p.case_id, k.region, m.metric, k.technology, '', u.id, k.year,
       CASE m.metric WHEN 'operating' THEN k.operating_mw
                     WHEN 'new_capacity' THEN k.new_mw_interval
                     WHEN 'retired_capacity' THEN k.retired_mw_interval
                     ELSE COALESCE(k.realized_load_factor, 0) END,
       CASE WHEN m.metric = 'load_factor' THEN k.operating_mw END
FROM capstock k JOIN dynerio_runs u ON u.id = k.run_id
JOIN prepared_cases p ON p.id = u.prepared_id
CROSS JOIN (
    SELECT 'operating' AS metric UNION ALL SELECT 'new_capacity' UNION ALL SELECT 'retired_capacity'
    UNION ALL SELECT 'load_factor'
) m
UNION ALL
SELECT p.case_id, f.region, m.metric, f.technology, f.material, u.id, f.year,
       CASE m.metric WHEN 'material_stock' THEN f.in_use_t
                     WHEN 'material_new' THEN f.new_t_interval ELSE f.end_of_life_t_interval END, NULL
FROM material_flows f JOIN dynerio_runs u ON u.id = f.run_id
JOIN prepared_cases p ON p.id = u.prepared_id
CROSS JOIN (
    SELECT 'material_stock' AS metric UNION ALL SELECT 'material_new' UNION ALL SELECT 'material_eol'
) m;

CREATE VIEW comparison_area_points AS
WITH number_of_members AS (
    SELECT area_code, model_code, COUNT(*) AS expected_regions
    FROM comparison_area_members
    GROUP BY area_code, model_code
)
SELECT p.case_id, m.area_code, p.metric, p.technology, p.material, p.dataset_id, p.year,
       CASE WHEN COUNT(p.value) = n.expected_regions THEN
           SUM(p.value * COALESCE(p.aggregation_weight, 1)) /
           CASE WHEN p.metric = 'load_factor' THEN NULLIF(SUM(p.aggregation_weight), 0) ELSE 1 END
       END AS value,
       COUNT(p.value) AS reported_regions, n.expected_regions, MAX(m.quality) AS geography_quality
FROM chart_points p
JOIN cases c ON c.id = p.case_id
JOIN comparison_area_members m ON m.model_code = c.model_code AND m.source_region = p.region
JOIN number_of_members n USING (area_code, model_code)
GROUP BY p.case_id, m.area_code, p.metric, p.technology, p.material, p.dataset_id, p.year;
