"""Publish stable Part subelements and guard links against geometric substitution.

FreeCAD 26.3 can recover a deleted LinkSub by matching its previous geometry,
and can re-encode a surviving mapped name when a compound changes size.
Capture only the dependent links to this sketch before a topology change.
FreeCAD updates them first. Correct only the references whose result differs
from the one specified by the entity handles and explicit coincidence aliases.
"""
import re

import FreeCAD as App

from .i18n import tr


_KEY = re.compile(r"slvs[PLS][0-9]+")
_LINKS = ("App::PropertyLinkSub", "App::PropertyXLinkSub")


def _incoming(sketch):
    """Find properties referring directly, through a container, or through a link."""
    roots = set()
    todo = [sketch]
    while todo:
        obj = todo.pop()
        if obj in roots:
            continue
        roots.add(obj)
        for root, path in obj.Parents:
            todo.extend(root.getSubObjectList(path))
        todo.extend(App.getLinksTo(obj))
    visited = set()
    for root in roots:
        for relation in root.InListProp:
            owner, name = relation.FromObj, relation.FromProp
            # XLinkSubList entries have no individual property name.
            for prop in [name] if name else owner.PropertiesList:
                if (owner, prop) in visited:
                    continue
                visited.add((owner, prop))
                kind = owner.getTypeIdOfProperty(prop)
                if kind.startswith(_LINKS) or kind == "App::PropertyXLink":
                    yield owner, prop


def _key(sketch, source, sub):
    if not source or not sub:
        return None
    owner, mapped, indexed = source.resolveSubElement(sub)
    if not owner or (owner != sketch and owner.getLinkedObject(True) != sketch):
        return None
    # Keep the native encoding opaque. Only the SlvSketch key and the
    # original path to the object are needed to restore a mapped link.
    key = (mapped or indexed).lstrip("?;").split(";", 1)[0].split(".", 1)[0]
    if _KEY.fullmatch(key):
        prefix = sub.split(";", 1)[0] if ";" in sub else sub.rpartition(".")[0]
        return (prefix.rstrip(".") + "." if prefix else ""), key
    return None


def _groups(value):
    # XLinkSubList uses (object, ()) for a whole-object dependency.
    # Flattening these groups would silently discard it on assignment.
    links = value if isinstance(value, list) else [value]
    return [(source, [names] if isinstance(names, str) else list(names))
            for source, names in links]


def _capture(sketch, mapping, aliases):
    pending = []
    for owner, prop in _incoming(sketch):
        value = getattr(owner, prop)
        if not isinstance(value, (tuple, list)):
            continue
        binder = prop == "Support" and owner.isDerivedFrom("PartDesign::SubShapeBinder")
        edits = {}
        original = _groups(value)
        for group, (source, names) in enumerate(original):
            for index, name in enumerate(names):
                identity = _key(sketch, source, name)
                if not identity:
                    continue
                prefix, key = identity
                if key.startswith("slvsP") and key[5:] in aliases:
                    key = f"slvsP{aliases[key[5:]]}"
                # A binder or a container path normalizes a '?' name to the
                # entire object. A bare SlvSketch key is an unresolved subname
                # that retains its identity through restore and later edits.
                missing = key if binder or prefix else "?" + key
                edits[group, index] = (source, prefix + mapping.get(key, missing))
        if edits:
            pending.append((owner, prop, edits, original if binder else None))
    return pending


def _repair(owner, prop, edits, binder_entries):
    value = getattr(owner, prop)
    current = _groups(value)
    # Native SubShapeBinder can collapse *all* subnames of a support to
    # a single whole-object entry on the first missing subelement.
    entries = binder_entries if binder_entries is not None else _groups(value)
    for (group, index), (source, expected) in edits.items():
        if (group >= len(entries) or entries[group][0] != source
                or index >= len(entries[group][1])):
            raise RuntimeError(tr('Link changed during publication of {0}.{1}', owner.Name, prop))
        entries[group][1][index] = expected
    if entries != current:
        if isinstance(value, list):
            replacement = entries
        else:
            names = entries[0][1]
            replacement = (value[0], names[0] if isinstance(value[1], str) else names)
        setattr(owner, prop, replacement)
        if (binder_entries is not None and owner.BindMode == "Synchronized"
                and all(names and all(_KEY.fullmatch(sub.rsplit(".", 1)[-1]) for sub in names)
                        for _, names in entries)):
            # SubShapeBinder::update() returns early if no shape was found,
            # otherwise leaving a stale copy of the deleted element.
            import Part
            owner.Shape = Part.Shape()


def publish(obj, shape, mapping, aliases):
    """Publish a local compound, keeping the object's placement and native links."""
    import Part

    if shape is None or shape.isNull():
        shape = Part.Compound([])
    previous = {key.split(";", 1)[0]: name for key, name in obj.Shape.ElementMap.items()}
    # Deleting a hidden construction point can create a new alias without
    # changing any public index. A plain geometry drag needs no link scan.
    pending = _capture(obj, mapping, aliases) if previous != mapping or aliases else ()
    shape.ElementMap = mapping
    shape.Placement = obj.Placement
    obj.Shape = shape
    for change in pending:
        _repair(*change)
