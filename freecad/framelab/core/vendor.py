"""Lazy vendor catalogue and document-local, reusable asset references."""

from dataclasses import dataclass
import FreeCAD as App

from .profil import VENDOR_ROOT, _config
from .transaction import transaction


@dataclass(frozen=True)
class Asset:
    path: str
    label: str
    vendor: str
    category: tuple
    kind: str
    package: str
    key: str
    aliases: tuple = ()
    preview: str = ""
    available: bool = True
    description: str = ""


_catalogue = None
_providers = {}
_assets = {}


def asset_catalogue(*, refresh=False):
    """Read lightweight config metadata only; never instantiate asset geometry."""
    global _catalogue, _providers, _assets
    if _catalogue is not None and not refresh:
        return _catalogue
    records, providers, identifiers = [], {}, set()
    for path in sorted(VENDOR_ROOT.glob("*/config.py")):
        package = path.parent.name
        config = _config(package)
        if not hasattr(config, "FRAMELAB_ASSETS"):
            continue
        providers[package] = config
        for key, data in config.FRAMELAB_ASSETS.items():
            logical = config.FRAMELAB_VENDOR_ID + "/" + key
            aliases = tuple(data.get("aliases", ()))
            for identifier in (logical,) + aliases:
                if identifier in identifiers:
                    raise ValueError("Duplicate vendor asset identifier: " + identifier)
                identifiers.add(identifier)
            preview = ""
            if data.get("preview"):
                candidate = (path.parent / data["preview"]).resolve()
                if path.parent.resolve() not in candidate.parents:
                    raise ValueError("Preview escapes vendor package")
                preview = str(candidate)
            records.append(Asset(logical, data.get("label", key), config.FRAMELAB_VENDOR_NAME,
                                 tuple(data["category"]), data["kind"], package, key,
                                 aliases, preview, data.get("available", True),
                                 data.get("description", "")))
    _catalogue, _providers = tuple(records), providers
    _assets = {identifier: asset for asset in records for identifier in (asset.path,) + asset.aliases}
    return _catalogue


def resolve_asset(asset_pathstr, *, kind=None):
    identifier = asset_pathstr.strip()
    asset_catalogue()
    asset = _assets.get(identifier)
    if asset is None:
        raise ValueError("Unknown vendor asset: " + identifier)
    if kind and asset.kind != kind:
        raise ValueError("Select a Profil section; this asset is " + asset.kind)
    return asset


def is_profil(obj):
    return obj is not None and all(name in obj.PropertiesList for name in
                                  ("AlignmentPoints", "MaterialCategory", "Shape", "ErrorMsg"))


def upgrade_asset_metadata(obj):
    """Apply a provider's explicit metadata migration, when installed."""
    identifier = getattr(obj, "AssetPath", getattr(obj, "AssetId", ""))
    try:
        asset = resolve_asset(identifier)
    except ValueError:
        return  # User sections and embedded assets need no installed provider.
    upgrade = getattr(_providers[asset.package], "upgrade_asset_metadata", None)
    if upgrade:
        upgrade(obj)


def reference_group(doc, *, create=False):
    group = next((o for o in doc.Objects if getattr(o, "FrameLabVendorReference", False)), None)
    if group is None and create:
        group = doc.addObject("App::DocumentObjectGroupPython", "VendorReference")
        group.Label = "VendorReference"
        group.addProperty("App::PropertyBool", "FrameLabVendorReference", "Vendor")
        group.FrameLabVendorReference = True
        group.setEditorMode("FrameLabVendorReference", 2)
        group.Proxy = ReferenceProxy()
        if App.GuiUp:
            from ..gui.vendor_reference import ReferenceViewProvider
            ReferenceViewProvider(group.ViewObject)
    return group


def asset_is_used(obj, group=None):
    group = group or reference_group(obj.Document)
    return any(user != group for user in obj.InList)


def _show_entry(obj):
    shown = obj.ReferenceListed or asset_is_used(obj)
    if App.GuiUp and obj.ViewObject.ShowInTree != shown:
        obj.ViewObject.ShowInTree = shown


class ReferenceProxy:
    """Poll inbound usage without introducing reverse dependency Links."""
    def __init__(self):
        self._snapshot = None

    def snapshot(self, obj):
        return tuple((a.Name, a.ReferenceListed, asset_is_used(a, obj)) for a in obj.Group
                     if "ReferenceListed" in a.PropertiesList)

    def mustExecute(self, obj):
        return self._snapshot != self.snapshot(obj)

    def execute(self, obj):
        for asset in obj.Group:
            if "ReferenceListed" not in asset.PropertiesList:
                continue
            if asset_is_used(asset, obj) and not asset.ReferenceListed:
                asset.ReferenceListed = True
            _show_entry(asset)
        self._snapshot = self.snapshot(obj)

    def onDocumentRestored(self, obj):
        self._snapshot = None

    def dumps(self):
        return None

    def loads(self, state):
        self._snapshot = None


def _register(doc, obj, asset, listed=True):
    for prop, value in (("AssetPath", asset.path), ("AssetKind", asset.kind)):
        if prop not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", prop, "Vendor")
        setattr(obj, prop, value)
        obj.setEditorMode(prop, 1)
    if "ReferenceListed" not in obj.PropertiesList:
        obj.addProperty("App::PropertyBool", "ReferenceListed", "Vendor")
        obj.setEditorMode("ReferenceListed", 2)
    obj.ReferenceListed = listed
    obj.Label = f"{asset.path} ({asset.label})"
    group = reference_group(doc, create=True)
    group.addObject(obj)
    if App.GuiUp:
        obj.Visibility = False  # Reference geometry stays out of the modelling view.
        _show_entry(obj)
    return obj


def link_vendor_asset(asset_pathstr, doc=None, *, kind=None, listed=True, recompute=True):
    """Return a document asset (not a new App::Link), reusing its logical ID.

    IDs such as apas/ALU_P6_2020 are not filesystem paths. A hidden reference
    is shown again on lookup unless listed=False is explicitly requested.
    """
    doc = doc or App.ActiveDocument
    if doc is None:
        raise ValueError("Open a document before importing a vendor asset")
    identifier = asset_pathstr.strip()
    # Embedded references remain usable when the original vendor package is absent.
    existing = next((o for o in doc.Objects if getattr(o, "AssetPath", None) == identifier), None)
    asset = None if existing else resolve_asset(identifier, kind=kind)
    if existing is None:
        existing = next((o for o in doc.Objects if getattr(o, "AssetPath", None) == asset.path
                         or (is_profil(o) and getattr(o, "AssetId", None) in
                             (asset.path,) + asset.aliases)), None)
    if existing and kind and getattr(existing, "AssetKind", asset.kind if asset else "") != kind:
        raise ValueError("Select a Profil section")
    if existing is None and not asset.available:
        raise ValueError(asset.description or "Asset geometry is not packaged")
    with transaction(doc, "Import vendor asset"):
        if existing is None:
            existing = _providers[asset.package].create_asset(doc, asset.key)
            if existing.Document != doc or (asset.kind == "profil" and not is_profil(existing)):
                raise ValueError("Vendor factory returned an incompatible asset")
        if "AssetPath" not in existing.PropertiesList:
            _register(doc, existing, asset, listed)
        else:
            group = reference_group(doc, create=True)
            if existing not in group.Group:
                group.addObject(existing)
            if existing.ReferenceListed != listed:
                existing.ReferenceListed = listed
            _show_entry(existing)
        upgrade_asset_metadata(existing)
        if recompute:
            doc.recompute()
    return existing


def collect_vendor_references(doc):
    """Adopt legacy imported Profil assets without replacing their fixed Links."""
    assets = {identifier: a for a in asset_catalogue() for identifier in (a.path,) + a.aliases}
    candidates = [(o, assets.get(getattr(o, "AssetId", ""))) for o in doc.Objects
                  if is_profil(o) and "AssetPath" not in o.PropertiesList]
    with transaction(doc, "Collect vendor references"):
        for obj, asset in candidates:
            if asset:
                _register(doc, obj, asset)
        doc.recompute()
    return reference_group(doc)


def hide_unused_assets(doc=None):
    """Hide unused entries in the tree; keep cached objects and all fixed Links."""
    doc = doc or App.ActiveDocument
    if doc is None:
        raise ValueError("No active document")
    hidden = []
    with transaction(doc, "Hide unused vendor assets"):
        group = collect_vendor_references(doc)
        if group:
            for obj in group.Group:
                if "ReferenceListed" in obj.PropertiesList and not asset_is_used(obj, group):
                    obj.ReferenceListed = False
                    if App.GuiUp:
                        obj.Visibility = False
                    _show_entry(obj)
                    hidden.append(obj)
            doc.recompute()
    return hidden
