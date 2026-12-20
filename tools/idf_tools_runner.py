import sys
import os
import runpy

IDF = r"C:\idf-src\esp-idf"
sys.path.insert(0, os.path.join(IDF, "tools"))

script = os.path.join(IDF, "tools", "idf_tools.py")
sys.argv = [script] + sys.argv[1:]
runpy.run_path(script, run_name="__main__")
