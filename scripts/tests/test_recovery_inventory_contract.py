"""Regression for Compose's JSON null endpoint options in CI."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    from check_active_overlay_contracts import check_recovery_inventory
    from network_recovery import EXPECTED, REPAIR_PRIORITY


def resolved_fixture():
    services = {service: {"networks": {key: None for key in keys}}
                for service, keys in EXPECTED.items()}
    services["gateway"]["networks"]["infra"] = {"gw_priority": 100}
    networks = {"infra": {"driver": "bridge", "internal": False, "enable_ipv6": True,
                          "ipam": {"config": [{"subnet": "10.42.42.0/24"},
                                              {"subnet": "fdcc:ad94:bacf:61a3::/64"}]}}}
    return services, networks


class InventoryContractTests(unittest.TestCase):
    def test_compose_null_endpoint_is_default_priority(self):
        services, networks = resolved_fixture()
        self.assertEqual(REPAIR_PRIORITY["pihole"], 0)
        check_recovery_inventory(services, networks)
        services["pihole"]["networks"]["infra"] = {}
        check_recovery_inventory(services, networks)

    def test_nondefault_gateway_priority_is_still_required(self):
        services, networks = resolved_fixture()
        for options in (None, {}, {"gw_priority": 0}, {"gw_priority": 50}):
            with self.subTest(options=options):
                services["gateway"]["networks"]["infra"] = options
                with self.assertRaisesRegex(AssertionError, "gateway priority drift: gateway"):
                    check_recovery_inventory(services, networks)

    def test_membership_and_bridge_drift_still_rejected(self):
        services, networks = resolved_fixture()
        del services["pihole"]["networks"]["infra"]
        with self.assertRaisesRegex(AssertionError, "network drift: pihole"):
            check_recovery_inventory(services, networks)
        services, networks = resolved_fixture()
        networks["infra"]["internal"] = True
        with self.assertRaises(AssertionError):
            check_recovery_inventory(services, networks)


if __name__ == "__main__":
    unittest.main()
