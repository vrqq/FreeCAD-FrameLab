"""Native PartDesign rendering with status icons and protected Init."""

from ..misc.resources import as_icon


class FeatureViewProvider:
    def __init__(self, view):
        self.Object = view.Object
        view.Proxy = self
        from .rendering import configure
        configure(view)

    def attach(self, view):
        self.Object = view.Object

    def getIcon(self):
        return as_icon("warning" if self.Object.ErrorMsg else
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
