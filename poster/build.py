"""Compile poster.typ to poster.pdf (python `typst` package; or use the typst CLI).

The 2D vector view uses data/vectors2d.json when it exists, else a schematic.
`--results` adds the result charts, the nearest-song panel and the conclusion (off by default).
`--demo` uses data/demo_*.json (random vectors, layout test only).
"""

import sys
from pathlib import Path

import typst

here = Path(__file__).parent
demo = "--demo" in sys.argv
prefix = "demo_" if demo else ""
inputs = {}
for key, name in (("sim", "similarity.json"), ("vec", "vectors2d.json")):
    if (here / "data" / (prefix + name)).exists():
        inputs[key] = f"data/{prefix}{name}"
if "--results" in sys.argv:
    inputs["results"] = "1"
out = here / ("poster_demo.pdf" if demo else "poster.pdf")
typst.compile(str(here / "poster.typ"), output=str(out), sys_inputs=inputs)
print("wrote", out, "inputs:", sorted(inputs))
