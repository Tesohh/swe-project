"""Compile poster.typ to poster.pdf (python `typst` package; or use the typst CLI).

The similarity panel appears when data/similarity.json exists.
`--demo` uses data/demo_similarity.json (random vectors, layout test only).
"""

import sys
from pathlib import Path

import typst

here = Path(__file__).parent
name = "demo_similarity.json" if "--demo" in sys.argv else "similarity.json"
inputs = {"sim": f"data/{name}"} if (here / "data" / name).exists() else {}
out = here / ("poster_demo.pdf" if "--demo" in sys.argv else "poster.pdf")
typst.compile(str(here / "poster.typ"), output=str(out), sys_inputs=inputs)
print("wrote", out, "with similarity panel" if inputs else "without similarity panel")
