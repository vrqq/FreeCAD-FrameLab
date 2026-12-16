"""Parametric ALUBoard Body/Init and the shared script/task-panel API."""

import json

import FreeCAD as App
import Part

from ..core.board_geometry import board_inputs, board_plans, board_shape
from ..core.context import parent_of, scope_of
from ..core.feature import PostFeature, UpstreamError, body_of, feature_key, placement_key
from ..core.transaction import transaction


def _source_key(obj):
    if obj is None:
        return None
    from ..core.api import steps
    init = steps(body_of(obj))[0]
    profil = init.Profil
    return (feature_key(obj), obj.Path.hashCode(), init.ProcessData,
            profil.Slots if profil else None, profil.AlignmentPoints if profil else None)


def _obstacles(sources):
    """Freeze nearby profile tips, including posts crossing the panel's corners.

    Only aluminium profile Bodies in the source containers participate. Fixed
    PostFeature references avoid a cycle when later machining refers to a board.
    """
    parents = {parent_of(body_of(obj)) for obj in sources}
    selected = {body_of(obj) for obj in sources}
    result = []
    for body in sources[0].Document.Objects:
        if (not getattr(body, 'FrameLabBody', False) or body in selected
                or parent_of(body) not in parents):
            continue
        tip = body.Tip
        if tip and hasattr(tip, 'ProcessData'):
            category = json.loads(tip.ProcessData).get('material_category', '')
            if category.lower() in ('aluminum', 'aluminium', 'alu'):
                result.append(tip)
    return result


def _validate_obstacles(items, sources, body=None):
    result = []
    for obj in items:
        if obj is not None and obj.isDerivedFrom('PartDesign::Body'):
            obj = obj.Tip
        if obj is None or obj.Document != sources[0].Document or not hasattr(obj, 'Shape'):
            raise ValueError("Obstacles must be shape features in the source document")
        if body and (obj == body or obj in body.Group or body in obj.OutListRecursive):
            raise ValueError("An obstacle depends on this ALUBoard")
        if obj not in sources and obj not in result:
            result.append(obj)
    return result


class ALUBoardInit(PostFeature):
    kind = 'Init'
    icon = 'board'
    material_categories = ('*',)

    def __init__(self, obj):
        super().__init__(obj)
        for typ, name, description in (
                ('LinkListGlobal', 'Inputs', 'Fixed aluminium PostFeatures forming the perimeter'),
                ('Enumeration', 'Slots', 'Continuous inner or side slot combination'),
                ('Length', 'Thickness', 'Panel thickness; initially the narrowest selected slot mouth'),
                ('Distance', 'Extension', 'Signed outward extension of each slot boundary'),
                ('LinkListGlobal', 'Obstacles', 'Additional members to cut around, such as corner posts')):
            obj.addProperty('App::Property'+typ, name, 'ALUBoard', description)
        obj.Slots = ['No compatible slots']
        self._plans_key = None
        self._plans = {}
        self._prepared = None

    def plans(self, obj):
        key = tuple(_source_key(source) for source in obj.Inputs)
        if key != getattr(self, '_plans_key', None):
            self._plans = board_plans(obj.Inputs)
            self._plans_key = key
        return self._plans

    def input_key(self, obj):
        return (tuple(_source_key(source) for source in obj.Inputs), str(obj.Slots),
                obj.Thickness.Value, obj.Extension.Value,
                tuple(feature_key(source) for source in obj.Obstacles),
                placement_key(scope_of(obj)))

    def execute(self, obj):
        key = None
        try:
            key = self.input_key(obj)
            if key == self._input_key and self.output_key(obj) == self._output_key:
                return
            plans = self.plans(obj)
            current = str(obj.Slots)
            names = list(plans)
            if current not in plans and current != 'No compatible slots':
                # Keep an invalidated choice visible instead of silently
                # switching a tabletop into an inset panel after a source edit.
                names.insert(0, current)
            if obj.getEnumerationsOfProperty('Slots') != names:
                obj.Slots = names
                obj.Slots = current if current in names else names[0]
            if str(obj.Slots) not in plans:
                raise ValueError("Selected slots are no longer continuous; choose another Slots combination")
            plan = plans[str(obj.Slots)]
            prepared = getattr(self, '_prepared', None)
            self._prepared = None
            shape = (prepared[1] if prepared and prepared[0] == key else
                     board_shape(plan, obj.Thickness.Value, obj.Extension.Value,
                                 list(obj.Inputs)+list(obj.Obstacles)))
            shape.transformShape(scope_of(obj).inverse().toMatrix(), True)
            obj.Shape = shape
            obj.ProcessData = json.dumps(dict(material_category='Board', operations=[],
                inputs=[source.Name for source in obj.Inputs], mode=plan['mode'],
                slots={choice['source'].Name: choice['slot'] for choice in plan['choices']},
                thickness=obj.Thickness.Value, extension=obj.Extension.Value))
            obj.ErrorMsg = ''
            self._snapshot = self.dependency_key(obj)
        except Exception as error:
            message = str(error) or type(error).__name__
            changed = obj.ErrorMsg != message
            obj.Shape = Part.Shape()
            obj.ProcessData = '{}'
            obj.ErrorMsg = message
            if changed and not isinstance(error, UpstreamError):
                App.Console.PrintWarning('FrameLab '+obj.Label+': '+message+'\n')
        try:
            self._input_key = self.input_key(obj)
        except Exception:
            self._input_key = key
        self._output_key = self.output_key(obj)

    def loads(self, state):
        super().loads(state)
        self._plans_key = None
        self._plans = {}
        self._prepared = None


def create_alu_board(items, *, slots=None, thickness=None, extension=0,
                     obstacles=None, parent=None, name='ALUBoard'):
    """Create a linked panel Body from unordered aluminium profile features.

    Slots is a key returned by board_plans(). Omit it to prefer an inner panel.
    Omitted obstacles discovers aluminium members in the source containers;
    an explicit list lets scripts choose other blockers or disable discovery.
    """
    from ..core.api import _creation_parent, _check_cycles, _show_tip, _view
    sources = board_inputs(items)
    plans = board_plans(sources)
    slots = slots or next(iter(plans))
    if slots not in plans:
        raise ValueError("Unknown or incompatible Slots combination")
    thickness = plans[slots]['thickness'] if thickness is None else float(thickness)
    obstacles = _validate_obstacles(_obstacles(sources) if obstacles is None else obstacles, sources)
    doc = sources[0].Document
    parent = parent if parent is not None else parent_of(body_of(sources[0]))
    if parent and parent.Document != doc:
        raise ValueError("The board container must belong to the source document")
    parent = _creation_parent(parent, *sources, *obstacles)
    shape = board_shape(plans[slots], thickness, float(extension), sources+obstacles)
    with transaction(doc, 'Create ALUBoard'):
        body = doc.addObject('PartDesign::Body', name)
        body.Label = 'ALUBoard'
        for marker in ('FrameLabBody', 'FrameLabBoard'):
            body.addProperty('App::PropertyBool', marker, 'FrameLab')
            setattr(body, marker, True)
            body.setEditorMode(marker, 2)
        if parent:
            parent.addObject(body)
        init = body.newObject('PartDesign::FeaturePython', 'Init')
        ALUBoardInit(init)
        init.Inputs, init.Obstacles = sources, obstacles
        init.Slots = list(plans)
        init.Slots = slots
        init.Thickness, init.Extension = thickness, extension
        init.Proxy._plans, init.Proxy._plans_key = plans, tuple(_source_key(source) for source in sources)
        init.Proxy._prepared = (init.Proxy.input_key(init), shape)
        _view(init)
        body.Tip = init
        _check_cycles(body)
        doc.recompute()
        if init.ErrorMsg:
            raise ValueError(init.ErrorMsg)
        _show_tip(body)
    return body


def update_alu_board(item, *, inputs=None, slots=None, thickness=None, extension=None, obstacles=None):
    """Edit the Init or its Body, participating in the caller's transaction."""
    from ..core.api import _check_cycles, steps
    init = steps(item)[0] if item.isDerivedFrom('PartDesign::Body') else item
    if not isinstance(getattr(init, 'Proxy', None), ALUBoardInit):
        raise ValueError("Select an ALUBoard Body or its Init")
    body = body_of(init)
    sources = board_inputs(init.Inputs if inputs is None else inputs)
    if any(source.Document != init.Document or body in source.OutListRecursive for source in sources):
        raise ValueError("ALUBoard inputs must be in its document and must not depend on the board")
    blockers = _validate_obstacles(init.Obstacles if obstacles is None else obstacles, sources, body)
    plans = board_plans(sources)
    selected = slots if slots is not None else str(init.Slots)
    if selected not in plans:
        raise ValueError("Select a continuous Slots combination")
    size = init.Thickness.Value if thickness is None else float(thickness)
    extent = init.Extension.Value if extension is None else float(extension)
    shape = board_shape(plans[selected], size, extent, sources+blockers)
    with transaction(init.Document, 'Edit ALUBoard'):
        init.Inputs, init.Obstacles = sources, blockers
        init.Slots = list(plans)
        init.Slots = selected
        if thickness is not None:
            init.Thickness = thickness
        if extension is not None:
            init.Extension = extension
        init.Proxy._plans, init.Proxy._plans_key = plans, tuple(_source_key(source) for source in sources)
        init.Proxy._prepared = (init.Proxy.input_key(init), shape)
        _check_cycles(body)
        init.Document.recompute()
        if init.ErrorMsg:
            raise ValueError(init.ErrorMsg)
    return init
