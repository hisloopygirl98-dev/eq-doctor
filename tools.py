"""Tools for the EQ Doctor agent.

Three tools the model can call:
  speaker_profile(name)  -> what the speaker can physically do
  lookup_preset(name)    -> a starting 10-band EQ curve
  compute_curve(bands)   -> validate/clamp a curve, check clipping risk

Band layout matches EveryWave: 31, 62, 125, 250, 500, 1k, 2k, 4k, 8k, 16k Hz.
Values are dB, range -12..+12.
"""

BAND_FREQS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]

SPEAKERS = {
    "soundcore select 2": {
        "type": "portable bluetooth speaker",
        "driver": "dual full-range, passive radiators",
        "bass_floor_hz": 55,
        "notes": "Strong low end for its size. Boosting below 60 Hz mostly "
                 "adds distortion, not audible bass. Muddiness usually "
                 "comes from too much 250-500 Hz.",
    },
    "generic bluetooth speaker": {
        "type": "portable bluetooth speaker",
        "driver": "single full-range",
        "bass_floor_hz": 80,
        "notes": "Small driver: deep-bass boost wastes headroom and rattles. "
                 "Cut mud (250-500 Hz) before boosting anything.",
    },
    "car speakers": {
        "type": "car door speakers",
        "driver": "6.5 inch coaxial",
        "bass_floor_hz": 45,
        "notes": "Cabin gain already lifts bass. Watch 125 Hz boom and "
                 "keep total boost modest to avoid amp clipping.",
    },
    "earbuds": {
        "type": "in-ear earbuds",
        "driver": "dynamic, sealed fit",
        "bass_floor_hz": 20,
        "notes": "Seal decides bass. Harshness lives at 4-8 kHz; small "
                 "cuts there beat big boosts elsewhere.",
    },
    "tv speakers": {
        "type": "tv built-in speakers",
        "driver": "small down-firing",
        "bass_floor_hz": 120,
        "notes": "Almost no real bass. Dialogue clarity comes from "
                 "1-4 kHz; boosting 31-62 Hz does nothing but clip.",
    },
}

PRESETS = {
    "flat":        [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "bass-boost":  [6, 6, 4, 2, 0, 0, 0, 1, 2, 2],
    "vocal-clarity": [-2, -2, -1, -3, -2, 2, 4, 3, 2, 0],
    "mud-cutter":  [0, 0, -1, -4, -4, 0, 2, 2, 1, 0],
    "night-mode":  [-4, -4, -2, 0, 2, 3, 2, 0, -2, -3],
    "party":       [5, 5, 3, 1, 0, 1, 2, 3, 3, 2],
    "podcast":     [-3, -3, -2, -1, 1, 3, 4, 2, 0, -2],
}


def speaker_profile(name: str) -> dict:
    """Look up what a speaker can physically reproduce."""
    key = name.strip().lower()
    for known, profile in SPEAKERS.items():
        if known in key or key in known:
            return {"speaker": known, **profile}
    return {
        "speaker": name,
        "type": "unknown",
        "bass_floor_hz": 80,
        "notes": "No profile on file; assuming a small speaker with an "
                 "80 Hz bass floor. Conservative boosts recommended.",
    }


def lookup_preset(name: str) -> dict:
    """Return a named starting curve as {freq_hz: dB}."""
    key = name.strip().lower().replace(" ", "-").replace("_", "-")
    if key not in PRESETS:
        return {"error": f"unknown preset '{name}'",
                "available": sorted(PRESETS)}
    return {"preset": key,
            "bands_db": dict(zip(BAND_FREQS, PRESETS[key]))}


def compute_curve(bands_db: dict, headroom_db: float = 3.0) -> dict:
    """Validate a curve: clamp to +-12 dB, apply headroom, flag clipping.

    bands_db maps frequency (Hz, int or str) to gain in dB. Missing bands
    default to 0. Returns the final curve plus safety diagnostics.
    """
    curve = {}
    for freq in BAND_FREQS:
        raw = bands_db.get(freq, bands_db.get(str(freq), 0))
        curve[freq] = max(-12.0, min(12.0, float(raw)))

    max_boost = max(curve.values())
    # Normalize so the hottest band sits at 0 dB (the relative curve the
    # user dials in), and report the preamp cut that keeps the boosted
    # signal from clipping: -(max boost + headroom).
    final = {f: round(v - max_boost, 1) for f, v in curve.items()}
    preamp_db = round(-(max_boost + headroom_db), 1) if max_boost > 0 else 0.0

    warnings = []
    if max_boost > 8:
        warnings.append(
            f"max boost {max_boost:+.0f} dB is very hot; expect distortion "
            "unless the source is quiet")
    bass_boost = max(curve[31], curve[62])
    if bass_boost > 6:
        warnings.append(
            "deep-bass boost above +6 dB: small speakers rattle instead "
            "of getting louder")
    return {
        "final_curve_db": final,
        "max_boost_db": max_boost,
        "recommended_preamp_db": preamp_db,
        "clipping_risk": "high" if max_boost > 8 else
                         "medium" if max_boost > 5 else "low",
        "warnings": warnings,
    }


TOOL_FUNCTIONS = {
    "speaker_profile": speaker_profile,
    "lookup_preset": lookup_preset,
    "compute_curve": compute_curve,
}
