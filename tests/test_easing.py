"""Unit tests for S-curve easing and audio ramp calculation."""

import math
import pytest


def calculate_scurve_volume(start_ratio: float, target_ratio: float, progress: float) -> float:
    """Calculates cosine smoothstep interpolation."""
    p = min(1.0, max(0.0, progress))
    eased = 0.5 * (1.0 - math.cos(math.pi * p))
    return start_ratio + (target_ratio - start_ratio) * eased


def test_scurve_endpoints():
    # At progress=0.0, returns start_ratio exactly
    assert calculate_scurve_volume(0.0, 1.0, 0.0) == 0.0
    assert calculate_scurve_volume(1.0, 0.0, 0.0) == 1.0

    # At progress=1.0, returns target_ratio exactly
    assert calculate_scurve_volume(0.0, 1.0, 1.0) == 1.0
    assert calculate_scurve_volume(1.0, 0.0, 1.0) == 0.0

    # At progress=0.5, returns midpoint exactly
    assert pytest.approx(calculate_scurve_volume(0.0, 1.0, 0.5), 1e-5) == 0.5


def test_scurve_smooth_gradient():
    """Verify that derivative starts and ends gentle (near 0 rate of change)."""
    step_0 = calculate_scurve_volume(0.0, 1.0, 0.05) - calculate_scurve_volume(0.0, 1.0, 0.0)
    step_mid = calculate_scurve_volume(0.0, 1.0, 0.525) - calculate_scurve_volume(0.0, 1.0, 0.475)

    # Gradient near the midpoint must be noticeably higher than near the onset
    assert step_mid > step_0
