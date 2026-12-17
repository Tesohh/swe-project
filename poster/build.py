"""Compile poster.typ to poster.pdf (python `typst` package; or use the typst CLI)."""

from pathlib import Path

import typst

here = Path(__file__).parent
typst.compile(str(here / "poster.typ"), output=str(here / "poster.pdf"))
print("wrote", here / "poster.pdf")
