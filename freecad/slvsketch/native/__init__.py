"""Optional C++ checks for the actual ctypes/libslvs boundary."""

import ctypes
from importlib import import_module


def _extension():
    # Installed packages keep the extension here. For out-of-tree development
    # builds, add the CMake build directory to PYTHONPATH instead.
    for name in (f"{__name__}._slvs_abi", "_slvs_abi"):
        try:
            return import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                raise
    return None


def verify(library, param, entity, constraint, system):
    """Check every bound field if the extension is available.

    An absent extension allows the portable ctypes implementation. An installed
    but incompatible extension must fail before the first solver call.
    """
    native = _extension()
    if native is None:
        return False
    if native.solve_address != ctypes.cast(library.Slvs_Solve, ctypes.c_void_p).value:
        raise RuntimeError(
            "SlvSketch native module and SLVS_LIBRARY use different libslvs builds. "
            "Rebuild _slvs_abi with the selected library and matching slvs.h."
        )
    for name, record in (
        ("Slvs_Param", param), ("Slvs_Entity", entity),
        ("Slvs_Constraint", constraint), ("Slvs_System", system),
    ):
        fields = {
            field: (getattr(record, field).offset, ctypes.sizeof(kind))
            for field, kind in record._fields_
        }
        layout = ctypes.sizeof(record), ctypes.alignment(record), fields
        if layout != getattr(native, name):
            raise RuntimeError(
                f"{name} layout differs from slvs.h. Check the SlvSketch binding "
                "and rebuild _slvs_abi with the matching solver header."
            )
    return True
