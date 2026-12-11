"""Volume ramp easing curves."""

import math


def ease(progress: float, curve_type: str = "scurve") -> float:
    """Map linear ramp progress (0..1) to eased progress (0..1).

    "scurve" is the cosine smoothstep 0.5 * (1 - cos(pi * p)): zero slope at
    both ends, so the volume starts and stops changing gently (no clicks).
    Anything else is linear.
    """
    p = min(1.0, max(0.0, progress))
    if curve_type == "scurve":
        return 0.5 * (1.0 - math.cos(math.pi * p))
    return p


def ramp_value(start: float, target: float, progress: float, curve_type: str = "scurve") -> float:
    """Value between start and target at the given ramp progress."""
    return start + (target - start) * ease(progress, curve_type)
