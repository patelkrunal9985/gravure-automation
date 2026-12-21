"""Tests for the Windows gravure: folder opener, its installer and the .bat.

Runs offline on Windows: works in temporary folders and uses a temporary
HKCU test key (HKCU\\Software\\GravureTest-...), never the real gravure:
registration. The handlers are run with Windows PowerShell.

Run: python scripts/test_open_folder_installer.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAT = ROOT / "worker" / "gravure-open-folder-installer.bat"
HANDLER = ROOT / "worker" / "gravure-open-folder.ps1"
INSTALLER = ROOT / "worker" / "gravure-open-folder-install.ps1"

sys.path.insert(0, str(ROOT / "scripts"))
import build_open_folder_installer as builder  # noqa: E402


def run_bat(args: list[str]) -> subprocess.CompletedProcess:
    argline = " ".join('"' + a.replace('"', '""') + '"' for a in args)
    cmdline = f'cmd.exe /d /c ""{BAT}" {argline}"'
    return subprocess.run(cmdline, capture_output=True, text=True, timeout=180)


def run_ps(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(script), *args],
        capture_output=True, text=True, timeout=180,
    )


def reg_exists(subkey: str) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey))
        return True
    except FileNotFoundError:
        return False


def reg_value(subkey: str, name: str):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
        return winreg.QueryValueEx(key, name)[0]


class OpenFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gravure-open-folder-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.tag = uuid.uuid4().hex[:8]
        self.reg_ps = rf"HKCU:\Software\GravureTest-{self.tag}"
        self.reg_win = rf"Software\GravureTest-{self.tag}"
        self.addCleanup(self._drop_test_key)
        self.root = self.tmp / "nas share"
        self.job_dir = self.root / "2627" / "June" / "SHELL GRAPHICS Pvt. Ltd" / "KG2627060203" / "Kreativ Files"
        self.job_dir.mkdir(parents=True)
        self.amp_dir = self.root / "2627" / "June" / "R&D Crew's Job" / "KG1" / "Customer Files"
        self.amp_dir.mkdir(parents=True)
        self.handler = self.tmp / "app" / "gravure-open-folder.ps1"
        self.config = self.tmp / "app" / "open-folder.json"

    def _drop_test_key(self):
        run_ps_bool = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             f"if (Test-Path -LiteralPath '{self.reg_ps}') {{ Remove-Item -LiteralPath '{self.reg_ps}' -Recurse -Force }}"],
            capture_output=True, text=True, timeout=60,
        )
        if run_ps_bool.returncode != 0:
            raise AssertionError(run_ps_bool.stderr)

    def install(self, *extra: str, roots: str | None = None) -> subprocess.CompletedProcess:
        args = [
            "-NoPause",
            "-HandlerPath", str(self.handler),
            "-ConfigPath", str(self.config),
            "-RegistryKey", self.reg_ps,
        ]
        if roots is not None:
            args += ["-Roots", roots]
        args += list(extra)
        return run_bat(args)

    def query(self, uri: str, config: Path | None = None) -> subprocess.CompletedProcess:
        return run_ps(HANDLER, "-Uri", uri, "-ConfigPath", str(config or self.config), "-PrintOnly")

    # -- generated .bat -------------------------------------------------

    def test_generated_bat_matches_sources(self):
        built = builder.build()
        self.assertEqual(BAT.read_bytes(), built,
                         "worker/gravure-open-folder-installer.bat is stale; run scripts/build_open_folder_installer.py")
        text = built.decode("utf-8")
        self.assertIn(builder.BEGIN, text)
        self.assertIn(builder.END, text)
        self.assertIn("Convert-GravureUriToRelative", HANDLER.read_text(encoding="utf-8"))

    # -- installer ------------------------------------------------------

    def test_install_registers_handler_and_files(self):
        result = self.install(roots=str(self.root))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Gravure folder opener installed", result.stdout)
        self.assertTrue(self.handler.is_file())
        self.assertEqual(self.handler.read_text(encoding="utf-8"), HANDLER.read_text(encoding="utf-8"))

        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(cfg["roots"], [str(self.root)])
        self.assertTrue(self.config.read_bytes().startswith(b"{"), "config must be UTF-8 without BOM")

        self.assertTrue(reg_exists(self.reg_win))
        self.assertEqual(reg_value(self.reg_win, ""), "URL:Gravure Folder Opener")
        self.assertEqual(reg_value(self.reg_win, "URL Protocol"), "")
        command = reg_value(self.reg_win + r"\shell\open\command", "")
        self.assertIn("powershell.exe", command.lower())
        self.assertIn("-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File", command)
        prefix, sep, rest = command.partition("-File ")
        self.assertTrue(sep, command)
        registered_handler, sep, suffix = rest.partition('"%1"')
        self.assertTrue(sep, command)
        self.assertEqual(suffix, "")
        # The registry stores the long form; compare the real files.
        self.assertEqual(
            os.path.normcase(os.path.realpath(registered_handler.strip().strip('"'))),
            os.path.normcase(os.path.realpath(str(self.handler))),
        )

    def test_install_normalises_host_and_replaces_old_handler(self):
        # Simulate an older/broken handler and re-run the installer over it.
        pre = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             f"New-Item -Path '{self.reg_ps}\\shell\\open\\command' -Force | Out-Null; "
             f"Set-Item -LiteralPath '{self.reg_ps}\\shell\\open\\command' -Value 'old command'"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(pre.returncode, 0, pre.stderr)
        result = run_ps(INSTALLER, "-NoPause", "-HandlerSource", str(HANDLER),
                        "-HandlerPath", str(self.handler), "-ConfigPath", str(self.config),
                        "-RegistryKey", self.reg_ps, "-Roots", "localhost")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(cfg["roots"], [r"\\localhost\KGAUTOMATION"])
        self.assertNotEqual(reg_value(self.reg_win + r"\shell\open\command", ""), "old command")

    def test_installer_refuses_foreign_registry_keys(self):
        foreign = rf"HKCU:\Software\GravureNotOurs-{self.tag}"
        result = run_ps(INSTALLER, "-NoPause", "-HandlerSource", str(HANDLER),
                        "-HandlerPath", str(self.handler), "-ConfigPath", str(self.config),
                        "-RegistryKey", foreign)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing to touch", result.stdout)
        self.assertFalse(self.handler.exists())
        self.assertFalse(self.config.exists())

    # -- handler --------------------------------------------------------

    def test_handler_opens_exact_folder_and_nearest_ancestor(self):
        self.install(roots=str(self.root))
        # First root unreachable, second root is the local test share.
        self.config.write_text(json.dumps({"roots": [r"Z:\NoSuchGravureRoot", str(self.root)]}), encoding="utf-8")

        ok = self.query("gravure:2627/June/SHELL%20GRAPHICS%20Pvt.%20Ltd/KG2627060203/Kreativ%20Files")
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(ok.stdout.strip(), str(self.job_dir))

        ok = self.query("gravure:2627/June/R%26D%20Crew%27s%20Job/KG1/Customer%20Files")
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(ok.stdout.strip(), str(self.amp_dir))

        # Missing leaf: open the nearest folder that still exists.
        missing = self.query("gravure:2627/June/SHELL%20GRAPHICS%20Pvt.%20Ltd/GONE/Kreativ%20Files")
        self.assertEqual(missing.returncode, 0, missing.stdout + missing.stderr)
        # Nearest existing parent of ...\SHELL GRAPHICS Pvt. Ltd\GONE\Kreativ Files.
        self.assertEqual(missing.stdout.strip(), str(self.job_dir.parent.parent))

        # Empty address opens the reachable share root.
        root_only = self.query("gravure:")
        self.assertEqual(root_only.returncode, 0, root_only.stdout + root_only.stderr)
        self.assertEqual(root_only.stdout.strip(), str(self.root))

    def test_handler_rejects_bad_addresses(self):
        self.install(roots=str(self.root))
        bad = [
            "gravure:2627/../../Windows",
            "gravure:2627/%2e%2e/%2e%2e/Windows",
            "gravure:2627%2f..%2f..%2fWindows",
            "gravure:2627/June/CON",
            "gravure:2627/June/bad:name",
            "gravure:2627/June/a*b",
            "gravure:2627/June/%00x",
            "gravure:2627//June",
            "gravure:2627/June/name%20",
            "gravure:2627/June/name.",
            "http://example.com",
            "not-a-uri",
            "",
        ]
        for uri in bad:
            with self.subTest(uri=uri):
                result = self.query(uri)
                self.assertNotEqual(result.returncode, 0, f"should reject {uri!r}")
                self.assertIn("ERROR", result.stdout, f"no clear error for {uri!r}")

    def test_handler_reports_unreachable_share(self):
        self.install(roots=str(self.root))
        self.config.write_text(json.dumps({"roots": [r"Z:\NoSuchGravureRoot", r"Z:\AlsoMissing"]}), encoding="utf-8")
        result = self.query("gravure:2627/June/Job")
        self.assertEqual(result.returncode, 3)
        self.assertIn("NAS share could not be reached", result.stdout)

    def test_handler_reads_config_with_bom_and_env_override(self):
        self.install(roots=str(self.root))
        # Older configs / notepad may save UTF-8 with BOM.
        self.config.write_bytes(b"\xef\xbb\xbf" + self.config.read_bytes())
        ok = self.query("gravure:2627/June/SHELL%20GRAPHICS%20Pvt.%20Ltd/KG2627060203/Kreativ%20Files")
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(ok.stdout.strip(), str(self.job_dir))

        env = dict(os.environ, GRAVURE_NAS_ROOTS=str(self.root))
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(self.handler), "-Uri", "gravure:2627/June/R%26D%20Crew%27s%20Job/KG1",
             "-ConfigPath", str(self.tmp / "missing.json"), "-PrintOnly"],
            capture_output=True, text=True, timeout=120, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.amp_dir.parent))

    # -- uninstall ------------------------------------------------------

    def test_uninstall_removes_registration_and_files(self):
        self.install(roots=str(self.root))
        self.assertTrue(reg_exists(self.reg_win))
        result = run_bat([
            "-NoPause", "-Uninstall",
            "-HandlerPath", str(self.handler),
            "-ConfigPath", str(self.config),
            "-RegistryKey", self.reg_ps,
        ])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("removed", result.stdout)
        self.assertFalse(reg_exists(self.reg_win))
        self.assertFalse(self.handler.exists())
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
