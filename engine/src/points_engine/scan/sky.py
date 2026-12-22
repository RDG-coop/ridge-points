"""Which pixels are sky (or otherwise clipped to a neutral white) and carry no surface colour.

Measured on Courtyard (2026-12-02): the overcast sky comes out uniformly 236-237 in all three
channels with zero saturation (the sensor clips it to a neutral grey-white, below 245, so the
earlier '> 245' test never caught it, and treetops and roof edges took sky colour). White
siding sits near 200 with saturation 10-20; the road near 190 with 12-18.
"""
from __future__ import annotations

import numpy as np

SKY_MIN_LEVEL = 228   # darkest channel at or above this ...
SKY_MAX_SAT = 4       # ... and channels within this of each other


def is_sky(rgb: np.ndarray, level: int = SKY_MIN_LEVEL, max_sat: int = SKY_MAX_SAT) -> np.ndarray:
    """rgb: (..., 3) uint8 or float. True where the pixel is sky-like (no colour to use)."""
    rgb = np.asarray(rgb)
    lo = rgb.min(axis=-1)
    hi = rgb.max(axis=-1)
    return (lo >= level) & ((hi - lo) <= max_sat)
