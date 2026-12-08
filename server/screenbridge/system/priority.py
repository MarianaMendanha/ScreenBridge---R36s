"""Keep the server polite: lower priority than the game, optional CPU pinning."""

from __future__ import annotations

import logging
import os

log = logging.getLogger("screenbridge.system")


def apply(cfg) -> dict:
    applied = {}
    nice = cfg.get("system", "nice")
    if nice:
        try:
            os.setpriority(os.PRIO_PROCESS, 0, int(nice))
            applied["nice"] = int(nice)
        except (OSError, AttributeError, ValueError) as e:
            log.warning("could not set nice=%s: %s", nice, e)
    aff = cfg.get("system", "cpu_affinity")
    if aff and hasattr(os, "sched_setaffinity"):
        try:
            cpus = {int(x) for x in aff.replace(" ", "").split(",") if x}
            os.sched_setaffinity(0, cpus)
            applied["cpu_affinity"] = sorted(cpus)
        except (OSError, ValueError) as e:
            log.warning("could not set cpu_affinity=%s: %s", aff, e)
    return applied
