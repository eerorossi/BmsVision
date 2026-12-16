"""Container health check: healthy while at least one battery was read recently."""

from __future__ import annotations

import os
import sys
import time


def main() -> int:
    path = os.environ.get("HEALTH_FILE") or "/tmp/bmsvision.health"
    try:
        interval = float(os.environ.get("POLL_INTERVAL") or 60)
    except ValueError:
        interval = 60.0
    max_age = interval * 3 + 60

    try:
        with open(path) as fh:
            last_ok = float(fh.read().strip())
    except (OSError, ValueError):
        print("no successful battery read yet", file=sys.stderr)
        return 1
    age = time.time() - last_ok
    if age > max_age:
        print(
            f"last successful battery read {age:.0f} s ago (limit {max_age:.0f} s)", file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
