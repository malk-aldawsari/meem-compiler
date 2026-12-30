# my_compiler/tests/__main__.py
"""كل الاختبارات في عملية واحدة: كل ملف tests/test_*.py. (البوابة scripts/gate.sh تشغّلها أجزاء متوازية.)"""
import glob
import importlib
import os
import sys
import unittest

if __name__ == "__main__":
    names = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_*.py")))
    modules = [importlib.import_module(f"my_compiler.tests.{name}") for name in names]
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromModule(m) for m in modules])
    result = unittest.TextTestRunner().run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
