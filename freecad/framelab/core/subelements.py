"""Sketch geometry references independent of the public BRep wire ordering.

FreeCAD 1.1.4 SketchObject::buildShape/getEdge adds ;SKT to public names.
SketchObject::convertSubName/checkSubName uses the corresponding ;g<ID>[v<pos>]
name for internal geometry. LinkSub properties persist and update these names.
"""

import re


# SketchObject::hasSketchMarker checks for ;SKT anywhere in the mapped name.
# Native history decorations (e.g. ;:H,V) may follow the operation marker.
_SKETCH_MARKER = ';SKT'
_PUBLIC_SKETCH = re.compile(r';([ge]\d+(?:v\d+)?);SKT.*\.(Edge|Vertex)\d+$')


def _prefix(source, name, mapped):
    full = source.resolveSubElement(name, True)[1]
    return full[:-len(mapped)] if mapped and full.endswith(mapped) else ''


def _coincident_external_vertex(sketch, internal):
    """Anchor a shared vertex to its defining external Coincident endpoint.

    Sketcher's public wire can name a shared vertex after a removable local
    edge. The explicit coincidence graph preserves its external identity.
    """
    match = re.fullmatch(r';[ge]\d+v\d+\.vertex(\d+)', internal)
    if not match:
        return internal
    selected = sketch.getGeoVertexIndex(int(match[1])-1)
    graph = {}
    for constraint in sketch.Constraints:
        if constraint.Type != 'Coincident' or not constraint.IsActive:
            continue
        a = (constraint.First, constraint.FirstPos)
        b = (constraint.Second, constraint.SecondPos)
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)
    connected, pending = {selected}, [selected]
    while pending:
        for endpoint in graph.get(pending.pop(), ()):
            if endpoint not in connected:
                connected.add(endpoint)
                pending.append(endpoint)
    if not any(geo <= -3 for geo, _ in connected):
        return internal
    aliases = sketch.Shape.ElementMap
    candidates = []
    index = 0
    while True:
        endpoint = sketch.getGeoVertexIndex(index)
        index += 1
        if endpoint[1] == 0:
            break
        if endpoint[0] > -3 or endpoint not in connected:
            continue
        mapped = sketch.resolveSubElement('vertex'+str(index))[1]
        external = re.fullmatch(r';e(\d+)v(\d+)\.vertex\d+', mapped)
        if not external:
            continue
        primitive = 'e'+external[1]
        # Construction external geometry does not survive in the public Shape.
        prefixes = (primitive+_SKETCH_MARKER, primitive+'v'+external[2]+_SKETCH_MARKER)
        if any(alias.startswith(prefixes) for alias in aliases):
            candidates.append(((int(external[1]), int(external[2])), mapped))
    return min(candidates)[1] if candidates else internal


def tracked_link(source, names, *, single=False):
    """Capture explicit sketch selections as native internal geometry links.

    Whole-object Face boundaries stay whole-object links. Point/Body factories
    request a single subelement so a later sketch addition cannot expand it.
    """
    names = list(names) or ['']
    if names == [''] and single and source.isDerivedFrom('Sketcher::SketchObject'):
        shape = source.Shape
        if len(shape.Edges) == 1 and not shape.Faces:
            names = ['Edge1']
        elif not shape.Edges and len(shape.Vertexes) == 1:
            names = ['Vertex1']
    result = []
    for name in names:
        if not name:
            result.append(name)
            continue
        owner, mapped, _ = source.resolveSubElement(name)
        match = _PUBLIC_SKETCH.fullmatch(mapped)
        if owner is not None and owner.isDerivedFrom('Sketcher::SketchObject'):
            internal = owner.resolveSubElement(';'+match[1])[1] if match else mapped
            if (not match and not re.fullmatch(r';[ge]\d+v\d+\.vertex\d+', internal)):
                result.append(name)
                continue
            selected = owner.getSubObject(mapped)
            if selected is None or selected.isNull():
                result.append(name)
                continue
            if re.fullmatch(r';[ge]\d+v\d+\.vertex\d+', internal):
                internal = _coincident_external_vertex(owner, internal)
            # Circle/ellipse seam points have no equivalent internal point:
            # Sketcher exposes their centre in edit mode. Keep their public map.
            candidate = owner.getSubObject(internal)
            if ((match and match[2] != 'Vertex')
                    or (selected.Point-candidate.Point).Length < 1e-7):
                name = _prefix(source, name, mapped)+internal
            else:
                name = _prefix(source, name, mapped)+mapped
        result.append(name)
    return source, result


def capture_link_property(obj, prop, *, single=False):
    """Apply the same capture to native Property-editor edits as to factories.

    Native topology notifications also call onChanged. Compare mapped identities
    before assigning so those notifications do not rebuild their shadow names.
    """
    proxy = obj.Proxy
    if getattr(proxy, '_capturing_reference', False) or obj.Document.Restoring:
        return
    multiple = 'LinkSubList' in obj.getTypeIdOfProperty(prop)
    value = getattr(obj, prop)
    links = value if multiple else [value]
    captured, changed = [], False
    for source, names in links:
        if source is None:
            captured.append((source, names))
            continue
        _, converted = tracked_link(source, names, single=single)
        old = [source.resolveSubElement(n)[1] or n for n in names]
        new = [source.resolveSubElement(n)[1] or n for n in converted]
        changed |= old != new
        captured.append((source, converted))
    if changed:
        proxy._capturing_reference = True
        try:
            setattr(obj, prop, captured if multiple else captured[0])
        finally:
            proxy._capturing_reference = False


def subelement_shape(source, name):
    """Resolve native references, rejecting construction geometry and deletion."""
    reference = name
    if name:
        owner, mapped, _ = source.resolveSubElement(name)
        if (owner is not None and owner.isDerivedFrom('Sketcher::SketchObject')
                and mapped.startswith(';g') and _SKETCH_MARKER not in mapped):
            indexed = mapped.rsplit('.', 1)[-1]
            if indexed.startswith('edge') and indexed[4:].isdigit():
                geo = int(indexed[4:])-1
            elif indexed.startswith('vertex') and indexed[6:].isdigit():
                geo, _ = owner.getGeoVertexIndex(int(indexed[6:])-1)
            else:
                raise ValueError('The referenced sketch geometry was deleted')
            if geo < 0 or geo >= owner.GeometryCount:
                raise ValueError('The referenced sketch geometry was deleted')
            if owner.getConstruction(geo):
                raise ValueError('The referenced sketch geometry is construction geometry')
        if (owner is not None and owner.isDerivedFrom('Sketcher::SketchObject')
                and mapped and _SKETCH_MARKER not in mapped):
            # The LinkSub getter exposes ExternalEdgeN, which getSubObject
            # only accepts through its mapped ;e<ID>.ExternalEdgeN form.
            reference = _prefix(source, name, mapped)+mapped
    shape = source.getSubObject(reference) if name else getattr(source, 'Shape', None)
    if shape is None or shape.isNull():
        raise ValueError('The referenced subelement is missing or was deleted')
    return shape


def display_name(source, name):
    """Show the current public index without discarding the stored identity."""
    if name:
        owner, mapped, indexed = source.resolveSubElement(name)
        if (owner is not None and owner.isDerivedFrom('Sketcher::SketchObject')
                and _SKETCH_MARKER in mapped):
            return _prefix(source, name, mapped)+indexed
        if (owner is not None and owner.isDerivedFrom('Sketcher::SketchObject')
                and mapped.startswith((';g', ';e')) and _SKETCH_MARKER not in mapped):
            geometry = mapped[1:].split('.', 1)[0]
            shape = owner.Shape
            public = shape.getElementIndexedName(geometry+_SKETCH_MARKER)
            if not public:
                # History-decorated aliases retain the same geometry identity.
                public = next((index for alias, index in shape.ElementMap.items()
                               if alias.startswith(geometry+_SKETCH_MARKER)), '')
            return _prefix(source, name, mapped)+public if public else name.rsplit('.', 1)[-1]
    return name


def subelement_key(source, name, shape):
    """Use public topology for caching; internal getSubObject builds fresh BReps."""
    if shape.ShapeType == 'Vertex':
        return ('Vertex', tuple(shape.Point))
    public = display_name(source, name)
    if public != name and public.rsplit('.', 1)[-1].startswith(('Edge', 'Vertex')):
        owner = source.resolveSubElement(name)[0]
        return (owner.Shape.getElement(public.rsplit('.', 1)[-1]).hashCode(),
                tuple(owner.getGlobalPlacement().toMatrix().A))
    return shape.hashCode()
