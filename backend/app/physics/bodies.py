"""Surface gravity for KSP celestial bodies (m/s²).

Used for TWR sanity checks. From the KSP wiki.
"""

G0 = 9.80665  # standard gravity, used in Tsiolkovsky regardless of body

SURFACE_GRAVITY: dict[str, float] = {
    "kerbol": 17.1,
    "moho": 2.7,
    "eve": 16.7,
    "gilly": 0.049,
    "kerbin": 9.81,
    "mun": 1.628,
    "minmus": 0.491,
    "duna": 2.94,
    "ike": 1.10,
    "dres": 1.13,
    "jool": 7.85,
    "laythe": 7.85,
    "vall": 2.31,
    "tylo": 7.85,
    "bop": 0.589,
    "pol": 0.373,
    "eeloo": 1.69,
}


def gravity(body: str) -> float:
    return SURFACE_GRAVITY.get(body.lower(), G0)
