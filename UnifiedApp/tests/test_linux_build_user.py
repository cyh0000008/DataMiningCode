"""Check privilege handoff without invoking sudo or modifying the repository."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest


BASH = (str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe")
        if os.name == "nt" else shutil.which("bash"))
HELPER = Path(__file__).resolve().parents[1] / "packaging/linux_build_user.sh"


@unittest.skipUnless(BASH and Path(BASH).is_file(), "Bash unavailable")
class LinuxBuildUserTests(unittest.TestCase):
    def run_guard(self, uid, sudo_user="", cli=""):
        env = os.environ.copy()
        env.update(TEST_UID=uid, SUDO_USER=sudo_user, MINING_LARK_CLI=cli)
        return subprocess.run(
            [BASH, "-c", '''
source "$1"
id() { if [[ "$1" == "-u" ]]; then echo "$TEST_UID"; else [[ "$1" == "alice" ]]; fi; }
sudo() { printf '<%s>\\n' "$@"; exit 0; }
# Use a child shell executable as the sudo stub so exec follows the real code path.
export -f sudo
sudo_path=$(mktemp -d)
printf '#!/usr/bin/env bash\\nsudo "$@"\\n' > "$sudo_path/sudo"
chmod +x "$sudo_path/sudo"
export PATH="$sudo_path:$PATH"
(ensure_linux_build_user '/project with spaces/update_linux.sh' 'python path'; echo ordinary-user)
result=$?
rm -f "$sudo_path/sudo"
rmdir "$sudo_path"
exit "$result"
''', "--", HELPER.as_posix()], env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15)

    def test_ordinary_user_continues(self):
        result = self.run_guard("1000")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "ordinary-user")

    def test_sudo_handoff_preserves_arguments(self):
        result = self.run_guard("0", "alice")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("<-H>\n<-u>\n<alice>\n<-->\n<bash>\n</project with spaces/update_linux.sh>\n<python path>", result.stdout)
        self.assertNotIn("ordinary-user", result.stdout)

    def test_explicit_cli_preserved_as_one_argument(self):
        result = self.run_guard("0", "alice", "/cli with spaces/lark-cli")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("<env>\n<MINING_LARK_CLI=/cli with spaces/lark-cli>\n<bash>", result.stdout)

    def test_direct_root_and_unknown_user_rejected(self):
        for user in ("", "root", "missing-user"):
            with self.subTest(user=user):
                result = self.run_guard("0", user)
                self.assertEqual(result.returncode, 1)
                self.assertIn("请用普通用户", result.stderr)
                self.assertNotIn("ordinary-user", result.stdout)
