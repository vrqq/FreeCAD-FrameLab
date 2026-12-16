"""SlvSketch. The solver interface can also be used outside FreeCAD."""

from . import slvs

__all__ = ["create", "slvs", *(key for key in vars(slvs) if key.startswith("SLVS_"))]
globals().update({key: value for key, value in vars(slvs).items() if key.startswith("SLVS_")})


def create(doc, container=None):
    """Create a sketch at the local origin of an optional container."""
    from .feature import create as create_feature
    return create_feature(doc, container)
