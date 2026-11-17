"""Run all test_*.py cases inside FreeCAD, without duplicating imported classes."""
import importlib
import json
from pathlib import Path
import sys
import unittest

import FreeCAD as App
import FreeCADGui as Gui


def run():
    root = Path(__file__).resolve().parent
    output = root.parent/'freecad/framelab/dev/temp'
    output.mkdir(exist_ok=True)
    sys.path.insert(0,str(root))
    # Interactive FreeCAD sessions may have loaded tests before a code reload.
    for path in root.glob('test_*.py'):
        sys.modules.pop(path.stem,None)
    importlib.invalidate_caches()
    previous = App.ActiveDocument
    selection = [(s.Object,list(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]

    def cases(suite):
        for item in suite:
            if isinstance(item,unittest.TestSuite):
                yield from cases(item)
            else:
                yield item

    suite = unittest.defaultTestLoader.discover(str(root),pattern='test_*.py')
    unique = {case.id():case for case in cases(suite)}
    with (output/'full_tests.log').open('w') as log:
        class Output:
            def write(self,text):
                log.write(text)
                sys.stdout.write(text)

            def flush(self):
                log.flush()
                sys.stdout.flush()

        try:
            result = unittest.TextTestRunner(stream=Output(),verbosity=2).run(
                unittest.TestSuite(unique.values()))
        finally:
            if previous and previous.Name in App.listDocuments():
                App.setActiveDocument(previous.Name)
            Gui.Selection.clearSelection()
            for obj,names in selection:
                for name in names or ['']:Gui.Selection.addSelection(obj,name)
    report = dict(success=result.wasSuccessful(),tests=result.testsRun,
                  failures=[(t.id(),msg) for t,msg in result.failures],
                  errors=[(t.id(),msg) for t,msg in result.errors],
                  skipped=[(t.id(),why) for t,why in result.skipped])
    (output/'full_tests.json').write_text(json.dumps(report,indent=2))
    return result


if __name__ == '__main__':
    run()
