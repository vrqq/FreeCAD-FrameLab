"""Coalesce native Profil property edits after FreeCAD has dirtied its Links."""

import FreeCAD as App
from PySide import QtCore

_pending = {}


def schedule_recompute(doc):
    if doc.Restoring or doc.Transacting or doc.Recomputing or doc.RecomputesFrozen:
        return
    name = doc.Name
    if name in _pending:
        return
    _pending[name] = doc

    def flush():
        target = _pending.pop(name, None)
        # A closed document's name may already have been reused.
        if target is None or App.listDocuments().get(name) != target:
            return
        if target.Restoring or target.Transacting or target.Recomputing or target.RecomputesFrozen:
            return
        target.recompute()

    QtCore.QTimer.singleShot(0, flush)
