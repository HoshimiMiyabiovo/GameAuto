from __future__ import annotations

import sys
from typing import List

from .hoyo_importer import (
    main as _generic_main,
)


def main(argv: List[str]) -> int:
    return _generic_main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
