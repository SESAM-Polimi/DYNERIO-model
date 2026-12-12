"""Reproduce the IIOA 2023 case using CVXLab and the published model inputs."""

from argparse import ArgumentParser
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

from cvxlab import Model
import pandas as pd

from prepare import SCENARIOS, prepare, write_input


ROOT = Path(__file__).resolve().parent


def export(database, output, dimensions):
    tables = [
        ("Production", "node", "production_eur_billion.csv", "output_eur_billion"),
        ("MaterialUse", "use", "material_use_kt.csv", "use_kt"),
        ("Recovery", "recovery", "recycling.csv", "recovered_legacy"),
    ]
    with sqlite3.connect(database) as connection:
        for dim, frame in dimensions.items():
            frame.to_sql(f"iioa_{dim}", connection, if_exists="fail")
        for table, rows, filename, value in tables:
            columns = [dimensions[rows].index.name, dimensions["case"].index.name, "values"]
            result = pd.read_sql_query(f'SELECT * FROM "{table}"', connection)[columns]
            result = result.join(dimensions[rows], on=columns[0]).join(dimensions["case"], on=columns[1])
            result = result.drop(columns=columns[:2]).rename(columns={"values": value})
            if table == "Recovery":
                group_keys = ["scenario", "sensitivity", "esm_region", "technology", "material"]
                result = result.sort_values([*group_keys, "year"])
                result["cumulative_legacy"] = result.groupby(group_keys)[value].cumsum()
            result.to_csv(output / filename, index=False)


def run(data, output, scenarios):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="iioa-", dir=output) as temp:
        runtime = Path(temp) / "model"
        shutil.copytree(ROOT / "model", runtime)
        model = Model(
            model_dir_name=runtime.name,
            main_dir_path=str(runtime.parent),
            model_settings_from="yml",
            input_data_files_type="csv",
            multiple_input_files=True,
            detailed_validation=True,
            log_level="warning",
        )
        dimensions, inputs = prepare(data, runtime, scenarios)
        model.initialize_model_environment()
        for table, (values, rows) in inputs.items():
            write_input(runtime / "input_data", table, values, rows, dimensions["case"])
        model.refresh_database_and_initialize_problem(force_overwrite=True)
        model.run_model(
            solver="HIGHS",
            solver_settings={"primal_feasibility_tolerance": 1e-9},
            solution_mode="sequential",
            sequential_solution_chain=["MRIO", "dynER"],
            force_overwrite=True,
        )
        statuses = model.core.problem.problem_status
        if statuses is None or len(statuses) != 2 or set(statuses.values()) != {"optimal"}:
            raise RuntimeError(f"Expected optimal MRIO and dynER solutions, got {statuses}")
        model.load_results_to_database(force_overwrite=True)
        database = model.paths.sqlite_database
        export(database, runtime, dimensions)
        for path in runtime.glob("*.csv"):
            path.replace(output / path.name)
        database.replace(output / "database.db")
    for problem, status in statuses.items():
        print(f"{problem}: {status}")
    print(f"Results: {output}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "Data")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--scenario", action="append", choices=[*SCENARIOS, *SCENARIOS.values()],
                        help="Scenario code or name. Repeat to select more than one. Defaults to both.")
    args = parser.parse_args()
    codes = {label: code for code, label in SCENARIOS.items()}
    scenarios = tuple(dict.fromkeys(codes.get(scenario, scenario) for scenario in (args.scenario or SCENARIOS)))
    run(args.data.resolve(), args.output.resolve(), scenarios)
