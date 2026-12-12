"""Small CVXLab extension for Excel's elementwise MAX(expression, 0)."""
import cvxpy as cp

def positive(x):
    """Used only with upstream parameters; keeps the dynER equations affine."""
    return cp.maximum(x, 0)
