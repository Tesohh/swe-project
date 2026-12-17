"""Count the poster words in text.json (names and sources are not in this file). Fails above 200.

Without --results the result charts text is not counted, same as in build.py."""

import json
import sys
from pathlib import Path

LIMIT = 200


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)


def main() -> int:
    data = json.loads((Path(__file__).parent / "text.json").read_text())
    if "--results" not in sys.argv:
        data.pop("results")  # only on the poster with build.py --results
    total = sum(len(s.split()) for s in strings(data))
    print(f"{total} words (limit {LIMIT})")
    return 0 if total <= LIMIT else 1


if __name__ == "__main__":
    sys.exit(main())
