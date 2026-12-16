"""Native PartDesign rendering with status icons and protected Init."""

from ..misc.resources import as_icon


class FeatureViewProvider:
    def __init__(self, view):
        self.Object = view.Object
        view.Proxy = self
        self._configure_base_path_reference()
        from .rendering import configure
        configure(view)

    def attach(self, view):
        self.Object = view.Object
        self._configure_base_path_reference()

    def _base_path_reference(self):
        if getattr(self.Object, "FeatureType", "") != "Init":
            return None
        body = self.Object.getParentGeoFeatureGroup()
        return getattr(body, "BasePathReference", None) if body else None

    def _configure_base_path_reference(self):
        reference = self._base_path_reference()
        if reference:
            reference.Visibility = False
            reference.ViewObject.ShowInTree = True

    def getIcon(self):
        return as_icon("warning" if self.Object.ErrorMsg else
                       getattr(self.Object.Proxy, 'icon', None) or
                       {"Miter": "miter", "AutoMiterJoint": "joint", "AutoTrim": "trim"}.get(
                           self.Object.FeatureType, "profile"))

    def updateData(self, obj, prop):
        if prop == "ErrorMsg":
            obj.ViewObject.signalChangeIcon()
        elif prop == "Profil" and getattr(obj, "FeatureType", "") == "Init":
            from .recompute import schedule_recompute
            schedule_recompute(obj.Document)

    def doubleClicked(self, view):
        import FreeCADGui as Gui
        from .body_activation import activate_body
        from .panels import EditPanel
        body = view.Object.getParentGeoFeatureGroup()
        if body in Gui.Selection.getSelection():
            activate_body(body)
            return True
        if getattr(body, 'FrameLabBoard', False) and view.Object.FeatureType == 'Init':
            from .board_panel import edit_board
            return edit_board(view.Object)
        if view.Object.FeatureType == 'AutoMiterJoint' and not Gui.Control.activeDialog():
            return edit_joint(view.Object.Controller)
        if view.Object.FeatureType == 'ALUAutoMount' and not Gui.Control.activeDialog():
            from .mount_panel import edit_mount
            arg = view.Object.JointCtrl
            return edit_mount(arg.Controller if arg else None)
        if view.Object.FeatureType == 'Init' and hasattr(view.Object, 'Asset'):
            from .mount_panel import edit_mount
            for obj in list(body.Group)+list(body.InList):
                feature = getattr(obj, 'MountFeature', obj)
                arg = getattr(feature, 'JointCtrl', None)
                if arg:
                    return edit_mount(arg.Controller)
            return False
        if Gui.Control.activeDialog() or view.Object.FeatureType not in ("Init", "Miter"):
            return False
        Gui.Control.showDialog(EditPanel(view.Object))
        return True

    def onDelete(self, view, subelements):
        # Native GUI owns the deletion transaction. Returning True bypasses
        # PartDesign's chain healing so deleted fixed Links become errors.
        obj = view.Object
        if obj.FeatureType == "Init":
            import FreeCADGui as Gui
            body = obj.getParentGeoFeatureGroup()
            # Whole-Body deletion is allowed; an independent Init is pinned.
            return body in Gui.Selection.getSelection()
        from ..core.api import steps
        body = obj.getParentGeoFeatureGroup()
        remaining = [step for step in steps(body) if step != obj]
        body.Tip = remaining[-1]
        if remaining:
            remaining[-1].Visibility = True
        return True

    def canDragObject(self, obj):
        return False

    def dumps(self):
        return None

    def loads(self, state):
        pass


def edit_joint(ctrl):
    import FreeCADGui as Gui
    from .panels import JointPanel
    if ctrl is None or Gui.Control.activeDialog():
        return False
    Gui.Control.showDialog(JointPanel(ctrl))
    return True


class ControllerViewProvider:
    def __init__(self, view):
        self.Object = view.Object
        view.Proxy = self

    def attach(self, view):
        self.Object = view.Object

    def getIcon(self):
        return as_icon('warning' if self.Object.ErrorMsg else 'joint')

    def updateData(self, obj, prop):
        if prop == 'ErrorMsg':
            obj.ViewObject.signalChangeIcon()

    def doubleClicked(self, view):
        return edit_joint(view.Object)

    def dumps(self):
        return None

    def loads(self, state):
        pass
