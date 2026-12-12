"""Location of local inputs and generated ENTICE artifacts."""

from pathlib import Path


DEFAULT_WORKSPACE = Path(__file__).resolve().parent / "work"


def add_workspace_argument(parser):
    parser.add_argument(
        "--workspace",
        type=Path,
        default=DEFAULT_WORKSPACE,
        help="Local directory with the T4.2 extracts, case inputs and results",
    )
