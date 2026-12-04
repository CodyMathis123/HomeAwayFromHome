"""Bounded continuity policy for SensorDash history queries.

Run with --check to enforce on provisioned dashboards. Use guarded_rollup
when adding new raw step rollups. No service or database access.
"""
import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
ROLLUP = re.compile(r'(max|avg)_over_time\((sensordash_(?:reading|accessory_power)_value\{[^}]*\})\[1i\]\)')
FAST_SECONDS = 15
VRAM_SECONDS = 45
STORAGE_SECONDS = 90


def guarded_rollup(dashboard, panel, target, fn, selector):
    primary = f"{fn}_over_time({selector}[1i])"
    mixed = ((dashboard, panel, target) in {
        ("sensordash", 1, "A"), ("overview", 200, "A"),
        ("portal-metrics", 9, "A"),
    })
    floor = (STORAGE_SECONDS if dashboard == "storage" else
             VRAM_SECONDS if (dashboard, panel) == ("sensordash", 121) else
             FAST_SECONDS)
    fallback = f"last_over_time({selector}[{floor}s])"
    if mixed:
        fallback += (
            f' default (last_over_time({selector}[{STORAGE_SECONDS}s])'
            ' and on(host,sensor) (sensordash_sensor_info_value{device_type="Storage"} == 1))'
        )
    return f"({primary} default {fallback})"


def apply_policy(dashboard, panel, target, expr):
    # Recognize already-guarded expressions by their exact generated form.
    # A new naked rollup, or edited fallback, fails the check.
    def replace(match):
        expected = guarded_rollup(dashboard, panel, target, *match.groups())
        start = match.start() - 1
        if start >= 0 and expr.startswith(expected, start):
            return match.group(0)
        return expected
    return ROLLUP.sub(replace, expr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    bad = []
    for path in sorted((ROOT / "grafana/dashboards").glob("*.json")):
        data = json.loads(path.read_text())
        panels = [p for parent in data["panels"] for p in (parent, *parent.get("panels", []))]
        for panel in panels:
            for target in panel.get("targets", []):
                expr = target.get("expr", "")
                if apply_policy(path.stem, panel["id"], target["refId"], expr) != expr:
                    bad.append((path.name, panel["id"], target["refId"]))
    if bad:
        raise SystemExit(f"Unprotected step rollups: {bad}")
    print("PASS: SensorDash history rollups use bounded cadence fallback")


if __name__ == "__main__":
    main()
