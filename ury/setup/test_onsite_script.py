"""The exit codes of scripts/onsite_install.sh. The real script runs in a throw-away bench folder with a stand-in for the
`bench` command, so no site is needed or touched:

    cd apps/ury && ../../env/bin/python -m unittest ury.setup.test_onsite_script
"""

import os
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "onsite_install.sh")
SITE = "stand-in.localhost"

# Answers like the real command for each call of the script. FAIL_AT names the call that fails (with the traceback
# `bench execute` prints for a raised OnsiteError).
FAKE_BENCH = """#!/bin/bash
echo "$*" >> "$CALLS"
if [ -n "${FAIL_AT:-}" ] && [[ "$*" == *"$FAIL_AT"* ]]; then
  echo "Traceback (most recent call last):"
  echo "  File \\"x.py\\", line 1, in finish"
  echo "ury.setup.onsite.OnsiteError: deploy_check に FAIL が 1 件あります（error page）。"
  exit 1
fi
case "$*" in
  *restaurant_in_pack*) echo "ダミー店";;
  *ury-datapack*--apply*) echo "取り込みました。";;
  *) echo "ok";;
esac
"""


class TestExitCodes(unittest.TestCase):
	def setUp(self):
		self.root = tempfile.mkdtemp()
		self.addCleanup(shutil.rmtree, self.root)
		scripts = os.path.join(self.root, "apps", "ury", "scripts")
		os.makedirs(scripts)
		os.makedirs(os.path.join(self.root, "sites", SITE))
		self.script = os.path.join(scripts, "onsite_install.sh")
		shutil.copy(SCRIPT, self.script)
		bin_dir = os.path.join(self.root, "bin")
		os.makedirs(bin_dir)
		fake = os.path.join(bin_dir, "bench")
		with open(fake, "w", encoding="utf-8") as handle:
			handle.write(FAKE_BENCH)
		os.chmod(fake, 0o755)
		self.pack = os.path.join(self.root, "pack.xlsx")
		open(self.pack, "w").close()
		self.calls = os.path.join(self.root, "calls.txt")
		self.env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"], CALLS=self.calls)

	def run_script(self, *options, fail_at=""):
		return subprocess.run(
			["bash", self.script, "--site", SITE, "--pack", self.pack, "--ignore-time", *options],
			env=dict(self.env, FAIL_AT=fail_at), capture_output=True, text=True, timeout=60,
		)

	def called(self):
		with open(self.calls, encoding="utf-8") as handle:
			return handle.read()

	def test_everything_well_is_zero(self):
		done = self.run_script("--apply", "--yes")
		self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
		self.assertIn("✓ 完了", done.stdout)

	def test_a_fail_of_the_last_deploy_check_is_nine_and_not_reported_as_done(self):
		done = self.run_script("--apply", "--yes", fail_at="ury.setup.onsite.finish")
		self.assertEqual(done.returncode, 9, done.stdout + done.stderr)
		self.assertIn("理由: deploy_check に FAIL が 1 件あります", done.stdout)
		self.assertNotIn("Traceback (most recent call last)", done.stdout)
		self.assertNotIn("✓ 完了", done.stdout)

	def test_without_apply_the_error_page_setting_is_only_announced(self):
		done = self.run_script()
		self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
		calls = self.called()
		self.assertIn('ury.setup.onsite.error_page --kwargs {"apply": 0}', calls)
		self.assertNotIn('{"apply": 1}', calls)
		self.assertNotIn("backup", calls)

	def test_with_apply_the_error_page_is_set_after_the_backup_and_before_the_pack(self):
		self.run_script("--apply", "--yes")
		lines = self.called().splitlines()
		backup = next(i for i, line in enumerate(lines) if line.endswith("backup"))
		setting = next(i for i, line in enumerate(lines) if 'error_page --kwargs {"apply": 1}' in line)
		imported = next(i for i, line in enumerate(lines) if "ury-datapack" in line and "--apply" in line)
		self.assertTrue(backup < setting < imported, lines)

	def test_when_the_error_page_cannot_be_set_nothing_is_imported(self):
		done = self.run_script("--apply", "--yes", fail_at='error_page --kwargs {"apply": 1}')
		self.assertEqual(done.returncode, 7, done.stdout + done.stderr)
		self.assertNotIn("ury-datapack " + self.pack + " --apply", self.called())

	def test_the_kitchen_name_reaches_the_data_pack_command(self):
		self.run_script("--apply", "--yes", "--kitchen-name", "ダミー厨房")
		packs = [line for line in self.called().splitlines() if "ury-datapack" in line]
		self.assertEqual(len(packs), 2)  # the plan and the import
		for line in packs:
			self.assertIn("--kitchen-name ダミー厨房", line)
