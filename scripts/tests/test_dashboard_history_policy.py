"""Guard every provisioned SensorDash step rollup against cadence drift."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/dashboard_history_policy.py"
spec = importlib.util.spec_from_file_location("dashboard_history_policy", SCRIPT)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class HistoryPolicyTests(unittest.TestCase):
    def test_all_provisioned_rollups_are_guarded(self):
        subprocess.run([sys.executable, str(SCRIPT), "--check"], check=True)

    def test_new_naked_rollup_is_detected_and_guard_is_idempotent(self):
        raw = 'max_over_time(sensordash_reading_value{kind="Power"}[1i])'
        fixed = policy.apply_policy("cooling-systems", 3, "A", raw)
        self.assertNotEqual(raw, fixed)
        self.assertIn('default last_over_time(', fixed)
        self.assertIn('[15s]', fixed)
        self.assertEqual(policy.apply_policy("cooling-systems", 3, "A", fixed), fixed)

    def test_slow_sensor_fallback_is_scoped(self):
        selector = 'sensordash_reading_value{kind="Temperature"}'
        mixed = policy.guarded_rollup("overview", 200, "A", "max", selector)
        self.assertIn('[15s]', mixed)
        self.assertIn('[90s]) and on(host,sensor)', mixed)
        self.assertIn('device_type="Storage"', mixed)
        self.assertIn('[90s]', policy.guarded_rollup("storage", 5, "A", "max", selector))
        self.assertIn('[45s]', policy.guarded_rollup("sensordash", 121, "A", "avg", selector))
