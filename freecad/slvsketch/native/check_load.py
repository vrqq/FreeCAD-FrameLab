"""Executed by freecadcmd in the CMake build's isolated application home."""

import FreeCAD as App

from pathlib import Path

from freecad.slvsketch import native, slvs

if not native.verify(slvs.library(), slvs.Slvs_Param, slvs.Slvs_Entity,
                     slvs.Slvs_Constraint, slvs.Slvs_System):
    raise RuntimeError("Missing native ABI probe")
extension = Path(native._extension().__file__).resolve()
print("SlvSketch native ABI verified", App.Version()[:3], extension, flush=True)
