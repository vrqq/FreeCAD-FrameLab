"""Participate in GUI task transactions, or own one for script calls."""

from contextlib import contextmanager

import FreeCAD as App


def finish_transaction(doc, *, abort=False):
    """Close owned transactions, including native transactions with no edits."""
    active = App.getActiveTransaction()
    if abort:
        doc.abortTransaction()
    else:
        doc.commitTransaction()
    # FreeCAD leaves the application transaction open when the document had
    # no changes (e.g. a cached asset lookup or cancelling an untouched panel).
    if active is not None and App.getActiveTransaction() == active:
        App.closeActiveTransaction(abort)


@contextmanager
def transaction(doc, label):
    # HasPendingTransaction stays False until the first mutation. The native
    # application transaction ID also detects an opened but still empty panel
    # transaction, preventing nested API calls from committing it prematurely.
    owner = App.getActiveTransaction() is None
    if owner:
        doc.openTransaction(label)
    try:
        yield
        if owner:
            finish_transaction(doc)
    except Exception:
        if owner:
            finish_transaction(doc, abort=True)
            doc.recompute()
        raise
