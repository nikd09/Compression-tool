"""Values normalised to specimen thickness, for comparing materials.

The tool measures displacement in mm, so stiffness comes out in MPa/mm and
displacement, creep and energy in mm-based units. Those describe the specimen:
a sample half as thick compresses half as far under the same stress and shows
about twice the MPa/mm, even when the material is the same. Dividing or
multiplying by the specimen height h0 gives the material values engineers
usually compare:

    stiffness (MPa/mm) x h0 (mm)       -> compressive modulus, MPa
    displacement (mm) / h0 x 100       -> strain, % of h0
    energy (MPa*mm) / h0               -> energy per volume, MJ/m^3 (= MPa)

Nothing is measured anew; only stored values and h0 are used. For thin
layers (h0 much smaller than the diameter) friction at the faces still makes
a thinner layer look somewhat stiffer, so equal thickness stays the cleanest
comparison.
"""

from __future__ import annotations

import pandas as pd

from .schema import Column

# (new key, source key, how, label EN, label DE, unit, number format)
_SPEC = (
    ("Modulus_common_MPa", "Stiffness_common_MPa_per_mm", "x", "Modulus (common band)", "Modul (gemeinsames Fenster)", "MPa", "0"),
    ("MaxStrain_norm_pct", "MaxDisp_mm", "pct", "Maximum strain", "Maximale Dehnung", "% of h₀", "0.00"),
    ("PermDef_norm_pct", "PermDef_cumulative_mm", "pct", "Total deformation", "Gesamtverformung", "% of h₀", "0.00"),
    ("Creep_norm_pct", "Creep_during_hold_mm", "pct", "Creep at peak load", "Kriechweg am Spitzenwert", "% of h₀", "0.000"),
    ("Modulus_relative_MPa", "Stiffness_relative_MPa_per_mm", "x", "Modulus (relative band)", "Modul (eigenes Fenster)", "MPa", "0"),
    ("Energy_norm_MJ_m3", "Energy_dissipated_MPa_mm", "div", "Energy dissipated per volume", "Dissipierte Energie je Volumen", "MJ/m³", "0.00"),
)

LABELS_DE = {key: de for key, _src, _how, _en, de, _u, _f in _SPEC}


def normalised_columns() -> list[Column]:
    """The six properties in their thickness-normalised form, in the usual order."""
    return [Column(key, "REAL", en, unit, "", fmt) for key, _s, _h, en, _de, unit, fmt in _SPEC]


def add_normalised(df: pd.DataFrame) -> pd.DataFrame:
    """Add the normalised columns, computed from the stored values and the
    `h0_mm` column. Rows without a thickness get empty values."""
    h0 = pd.to_numeric(df["h0_mm"], errors="coerce") if "h0_mm" in df.columns else pd.Series(float("nan"), index=df.index)
    h0 = h0.where(h0 > 0)
    for key, src, how, *_ in _SPEC:
        v = pd.to_numeric(df[src], errors="coerce") if src in df.columns else pd.Series(float("nan"), index=df.index)
        if how == "x":
            df[key] = v * h0
        elif how == "pct":
            df[key] = v / h0 * 100.0
        else:
            df[key] = v / h0
    return df
