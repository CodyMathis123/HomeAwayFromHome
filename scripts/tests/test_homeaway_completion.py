"""Completion is parser-driven, read-only and uses actual Bash completion."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("homeaway_completion", ROOT / "scripts/homeaway.py")
manager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manager)


class CompletionTests(unittest.TestCase):
    def test_commands_and_flags(self):
        self.assertEqual(set(manager.completion_candidates([""])),
                         {"install", "update", "backup", "status", "doctor", "-h", "--help"})
        for name in ("status", "doctor"):
            self.assertEqual(set(manager.completion_candidates([name, ""])), {"-h", "--help"})
        for name in ("install", "update", "backup"):
            self.assertIn("--apply", manager.completion_candidates([name, "--a"]))
            self.assertNotIn("--apply", manager.completion_candidates([name, "--plan", ""]))
        self.assertEqual(manager.completion_candidates(["unknown", ""]), [])

    def test_target_values_and_no_sensitive_value_suggestions(self):
        expected = {"ui", "portal", "computers", "dashboards", "core"}
        for words in (["update", "--target", ""], ["update", "--target", "=", ""]):
            self.assertEqual(set(manager.completion_candidates(words)), expected)
        self.assertEqual(manager.completion_candidates(["update", "--target", "da"]), ["dashboards"])
        self.assertEqual(manager.completion_candidates(["update", "--target=da"]), ["--target=dashboards"])
        self.assertNotIn("--target", manager.completion_candidates(["update", "--target", "ui", ""]))
        self.assertEqual(manager.completion_candidates(["backup", "--recipient", ""]), [])
        self.assertEqual(manager.completion_candidates(["backup", "--recipient=age"]), [])
        self.assertEqual(manager.completion_candidates(["update", "--", ""]), [])

    def test_hidden_protocol_does_not_execute_operations(self):
        with patch.object(manager, "require_login_user"), patch.object(manager, "verify_checkout"), patch.object(manager, "execute") as run, patch("builtins.print") as output:
            self.assertEqual(manager.main(["--_complete", "update", "--target", "da"]), 0)
            output.assert_called_once_with("dashboards")
            run.assert_not_called()

    @unittest.skipIf(os.geteuid() == 0, "installer intentionally refuses root")
    def test_installer_and_bash_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = {**os.environ, "HOME": tmp, "XDG_DATA_HOME": str(home / "share"),
                   "BASH_COMPLETION_USER_DIR": str(home / "completion"),
                   "PATH": str(home / ".local/bin") + os.pathsep + os.environ["PATH"]}
            installer = ROOT / "scripts/install-homeaway-command.sh"
            path = home / "completion/completions/homeaway"
            for mode in ("--plan", "--apply", "--apply"):
                subprocess.run(["bash", str(installer), mode], env=env, check=True, capture_output=True)
                self.assertEqual(path.exists(), mode == "--apply")
            # Exercise the registered function with Bash's cursor-word arrays.
            for expression, expected in (
                ('COMP_WORDS=(homeaway up); COMP_CWORD=1', {"update"}),
                ('COMP_WORDS=(homeaway update --target ""); COMP_CWORD=3',
                 {"ui", "portal", "computers", "dashboards", "core"}),
                ('COMP_WORDS=(homeaway update --target = da); COMP_CWORD=4', {"dashboards"}),
                ('COMP_WORDS=(homeaway update --plan --a); COMP_CWORD=3', set()),
            ):
                result = subprocess.run(["bash", "-c", 'source "$BASH_COMPLETION_USER_DIR/completions/homeaway"; ' + expression + '; _homeaway_complete; printf "%s\\n" "${COMPREPLY[@]}"'],
                                        env=env, check=True, text=True, capture_output=True)
                self.assertEqual(set(result.stdout.split()) - {""}, expected)
            path.write_text("# unmanaged\n")
            result = subprocess.run(["bash", str(installer), "--apply"], env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(path.read_text(), "# unmanaged\n")


if __name__ == "__main__":
    unittest.main()
