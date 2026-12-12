"""Run the supplementary DYNERIO example in CVXLab."""

from argparse import ArgumentParser
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from cvxlab import Model
from cvxpy import installed_solvers

from prepare import write_inputs, write_sets
from supplementary import Supplement


ROOT = Path(__file__).resolve().parent
MODEL = ROOT / "cvxlab_model"
CHAIN = ["MRIO", "CapStock", "dynER"]


def solve(supplement, output, solver):
    if solver not in installed_solvers():
        raise ValueError(f"{solver} is unavailable. Install the solver before running the example.")
    settings = {"Method": 0, "Presolve": 0} if solver == "GUROBI" else {"presolve": "off", "simplex_strategy": 4}
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="dynerio-", dir=output) as temp:
        runtime = Path(temp) / MODEL.name
        shutil.copytree(MODEL, runtime)

        model = Model(
            model_dir_name=runtime.name,
            main_dir_path=str(runtime.parent),
            model_settings_from="yml",
            input_data_files_type="csv",
            multiple_input_files=True,
            detailed_validation=True,
            log_level="warning",
        )
        write_sets(runtime / "sets.xlsx")
        model.initialize_model_environment()
        write_inputs(Supplement(supplement), runtime / "input_data")
        model.refresh_database_and_initialize_problem(force_overwrite=True)
        model.run_model(
            solver=solver,
            solver_settings=settings,
            solution_mode="sequential",
            sequential_solution_chain=CHAIN,
            force_overwrite=True,
        )
        statuses = model.core.problem.problem_status
        if statuses is None or len(statuses) != len(CHAIN) or set(statuses.values()) != {"optimal"}:
            raise RuntimeError(f"Expected an optimal solution for each module, got {statuses}")
        model.load_results_to_database(force_overwrite=True)
        destination = output / "database.db"
        model.paths.sqlite_database.replace(destination)

    for problem, status in statuses.items():
        print(f"{problem}: {status}")
    print(f"Results: {destination}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--supplement", type=Path, required=True, help="Local copy of the publisher’s supplementary XLSX.")
    parser.add_argument("--solver", choices=("HIGHS", "GUROBI"), default="HIGHS")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    arguments = parser.parse_args()
    solve(arguments.supplement.resolve(strict=True), arguments.output.resolve(), arguments.solver)
