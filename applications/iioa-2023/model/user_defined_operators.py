"""Fixed linear operators assembled from the original supply–use system."""

from pathlib import Path

import cvxpy as cp
import numpy as np
from scipy.sparse import load_npz


def respond(demand_shocks):
    """Apply the Leontief responses to background and capacity-related demand."""
    response = np.load(Path(__file__).with_name("leontief_response.npy"), allow_pickle=False)
    return cp.Constant(response) @ demand_shocks


def use(output):
    """Recover material transactions by supplier and consuming activity."""
    coefficients = load_npz(Path(__file__).with_name("material_coefficients.npz"))
    return cp.Constant(coefficients) @ output
