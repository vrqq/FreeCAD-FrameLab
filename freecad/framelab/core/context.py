"""Container and coordinate conventions shared by document features."""
import FreeCAD as App


def is_part(obj):
    """Includes native Assembly::AssemblyObject, an App::Part subclass."""
    return obj is not None and obj.isDerivedFrom('App::Part')


def parent_of(obj):
    return obj.getParentGroup() or obj.getParentGeoFeatureGroup()


def scope_of(obj):
    parent = obj.getParentGeoFeatureGroup()
    return parent.getGlobalPlacement() if parent else App.Placement()


def shape_to_scope(source, obj):
    # Source.Shape already includes source.Placement, but not its ancestors.
    return scope_of(obj).inverse().multiply(source.getGlobalPlacement()).multiply(
        source.Placement.inverse())
