"""Desktop wheel selection and the actual files passed to Flet. No network or user files."""
import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from isolation import ROOT, isolate

isolate()

from flet_anim.live2d import runtime as cubism
from flet_anim.spine import runtime as spine

from app import bootstrap, paths
from app.core import runtimes
from app.studio import paths as studio_paths
from app.studio import toolchain
from app.version import __version__

with mock.patch.object(sys, "path", [str(ROOT / "scripts/tools"), *sys.path]):
    import anim_package
    import linux_deb
    import macos_target
    import web_fonts
    import windows_portable

    import build


class Selection(unittest.TestCase):
    def test_spawned_helper_does_not_import_the_editor(self):
        probe = """
import runpy, sys
runpy.run_path('main.py', run_name='__mp_main__')
from app.desktop import host
print(sorted({'app.ui.app', 'flet', 'flet_anim', 'numpy'} & set(sys.modules)))
"""
        loaded = subprocess.check_output([sys.executable, "-B", "-c", probe], cwd=ROOT, text=True)
        self.assertEqual(loaded.strip(), "[]")

    def test_font_cache_repairs_truncation_retries_with_a_limit_and_reuses_the_result(self):
        valid = b"wOF2" + bytes(4) + (64).to_bytes(4) + bytes(52)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(web_fonts, "FONTS", Path(folder)), \
                mock.patch.object(web_fonts, "ROOT", Path(folder).parent), \
                mock.patch.object(web_fonts, "names", return_value=["noto.woff2"]), \
                mock.patch.object(web_fonts.time, "sleep") as delay, \
                mock.patch.object(web_fonts.urllib.request, "urlopen") as fetch:
            font = Path(folder) / "noto.woff2"
            font.write_bytes(valid[:-1])
            fetch.side_effect = [TimeoutError(), io.BytesIO(valid[:-1]), io.BytesIO(valid)]
            web_fonts.ensure()
            web_fonts.ensure()
            self.assertEqual((font.read_bytes(), fetch.call_count, delay.call_count), (valid, 3, 2))
            font.unlink()
            fetch.side_effect = TimeoutError()
            with self.assertRaises(OSError):
                web_fonts.ensure()
            self.assertEqual(fetch.call_count, 7)
            self.assertFalse(font.exists())

    def test_lock_and_packager_agree(self):
        manifest = tomllib.loads((ROOT / "pixi.toml").read_text(encoding="utf-8"))
        self.assertEqual(manifest["workspace"]["version"], __version__)
        self.assertEqual(manifest["pypi-dependencies"]["flet-anim"]["version"], "==" + anim_package.ANIM_VERSION)
        lock = (ROOT / "pixi.lock").read_text(encoding="utf-8")
        url, checksum = anim_package.PORTABLE.split("#sha256=")
        self.assertIn(f"- pypi: {url}\n  name: flet-anim\n  version: {anim_package.ANIM_VERSION}\n  sha256: {checksum}", lock)
        wheels = set(re.findall(r"flet_anim-" + re.escape(anim_package.ANIM_VERSION) + r"-py3-none-([\w.]+)\.whl", lock))
        self.assertEqual(wheels, {"any", "macosx_26_0_arm64", "macosx_26_0_x86_64", "win_amd64",
                                  "manylinux_2_28_aarch64", "manylinux_2_28_x86_64"})

    def test_bootstrap(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(paths, "ROOT", Path(folder)), \
                mock.patch.object(bootstrap, "is_packaged", return_value=True), mock.patch.object(sys, "dont_write_bytecode", True):
            home = paths.bundled_cubism_home()
            paths.bundled_spine_home().mkdir(parents=True)
            env = {"PIXI_PROJECT_ROOT": folder}
            bootstrap.prepare_environment(env)
            self.assertNotIn("PIXI_PROJECT_ROOT", env)
            self.assertEqual(env["FLET_SPINE_HOME"], str(paths.bundled_spine_home()))
            self.assertEqual(env["FLET_ANIM_LIVE2D_HOME"], str(paths.live2d_home()))
            home.mkdir()
            bootstrap.prepare_environment(env := {})
            self.assertEqual(env["FLET_ANIM_LIVE2D_HOME"], str(home))
            env = {"FLET_SPINE_HOME": "own", "FLET_ANIM_LIVE2D_HOME": "own"}
            bootstrap.prepare_environment(env)
            self.assertEqual(env["FLET_SPINE_HOME"], "own")
            self.assertEqual(env["FLET_ANIM_LIVE2D_HOME"], "own")

    def test_editor_matches_player(self):
        with mock.patch.object(toolchain.app_config, "get", return_value=None), tempfile.TemporaryDirectory() as folder:
            self.assertEqual(toolchain.find_cubism_core(), cubism.core_library())
            path = Path(folder) / cubism.CORE
            with mock.patch.dict(os.environ, FLET_ANIM_CUBISM_CORE=str(path)):
                self.assertIsNone(toolchain.find_cubism_core())
                path.touch()
                self.assertEqual(toolchain.find_cubism_core(), path.resolve())

    def test_absent_demo_is_optional(self):
        with mock.patch.object(runtimes.anim, "sample", side_effect=FileNotFoundError):
            self.assertIsNone(runtimes.demo_model())

    def test_no_compiler_prompt_in_a_packaged_app(self):
        with mock.patch.object(runtimes, "is_packaged", return_value=True):
            self.assertFalse(runtimes.RuntimeStatus((), False).live2d_offered)

    def test_never_package_a_local_sdk(self):
        with mock.patch.dict(os.environ, FLET_ANIM_LIVE2D_HOME="explicit"), tempfile.TemporaryDirectory() as folder:
            self.assertRaises(SystemExit, anim_package.stage_runtimes, Path(folder), slim=False)
            self.assertFalse(list(Path(folder).iterdir()))


class WindowsPortable(unittest.TestCase):
    def test_helpers_use_the_private_interpreter(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(paths, "ROOT", Path(tmp)), \
                mock.patch.dict(os.environ, FLET_PLATFORM=""), mock.patch.object(sys, "platform", "win32"):
            self.assertFalse(paths.is_packaged())
            (paths.ROOT / "native").mkdir()
            (paths.ROOT / "native/Fuwamado.portable").touch()
            self.assertTrue(paths.is_packaged())
            self.assertEqual(studio_paths.app_command("app.studio.psd_worker", "--help"),
                             [sys.executable, "-B", "-u", "-m", "app.studio.psd_worker", "--help"])
            self.assertFalse(runtimes.RuntimeStatus((), False).live2d_offered)

    def test_client_and_python_match_project(self):
        manifest = tomllib.loads((ROOT / "pixi.toml").read_text(encoding="utf-8"))
        flet = manifest["pypi-dependencies"]["flet"]["version"].removeprefix("==")
        self.assertIn(f"/v{flet}/", windows_portable.CLIENT[0])
        python = manifest["dependencies"]["python"].removesuffix(".*")
        self.assertIn(f"cpython-{python}.", windows_portable.PYTHON[0])
        self.assertIn("..\\program", windows_portable.ISOLATED_PATH.splitlines())
        self.assertIn("import site", windows_portable.ISOLATED_PATH.splitlines())

    def test_corrupt_client_never_reaches_the_build(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(windows_portable, "ROOT", Path(tmp)), \
                mock.patch.object(windows_portable.urllib.request, "urlopen", return_value=io.BytesIO(b"client")) as fetch:
            source, sha = "https://example.com/test.zip", hashlib.sha256(b"client").hexdigest()
            self.assertRaises(SystemExit, windows_portable.fetch, source, "0" * 64)
            fetch.return_value = io.BytesIO(b"client")
            cached = windows_portable.fetch(source, sha)
            self.assertEqual(windows_portable.fetch(source, sha), cached)
            cached.write_bytes(b"incorrect")
            self.assertRaises(SystemExit, windows_portable.fetch, source, sha)
            self.assertEqual(fetch.call_count, 2)

    def test_cross_build_runtime_selection(self):
        fake = io.BytesIO()
        with zipfile.ZipFile(fake, "w") as wheel:
            for family in spine.PINS:
                for name in anim_package.WIN_SPINE:
                    wheel.writestr(f"flet_anim/_runtimes/spine/abi{spine.ABI}/{family}/{name}", b"x")
            for name in anim_package.WIN_NOTICES:
                wheel.writestr("flet_anim/_runtimes/licenses/" + name, b"x")
            for name in anim_package.WIN_CUBISM:
                wheel.writestr("flet_anim/_runtimes/cubism-win32-x86_64/" + name, b"x")
            wheel.writestr("flet_anim/_runtimes/private.model3.json", b"x")
        for slim in (False, True):
            with tempfile.TemporaryDirectory() as tmp, mock.patch.object(windows_portable, "locked_wheel", return_value=fake.getvalue()):
                program = Path(tmp)
                windows_portable.runtimes(program, slim=slim)
                names = [p.relative_to(program).as_posix() for p in program.rglob("*") if p.is_file()]
                self.assertIn("native/Fuwamado.portable", names)
                self.assertFalse(any("private" in n for n in names))
                self.assertEqual("native/cubism/Live2DCubismCore.dll" in names, not slim)
                names += ["native/examples/lumi/lumi." + ext for ext in ("png", "json", "atlas")]
                names += ["native/converter/" + n for n in ("LICENSE", "THIRD_PARTY_NOTICES.md", "lpk_spine_converter.dll")]
                if not slim:
                    names += ["native/webfonts/a.ttf", "site-packages/flet_web/web/index.html"]
                with mock.patch.object(build.web_fonts, "names", return_value=["a.ttf"]):
                    build.audit_files(names, slim=slim, windows=True)
                    names.remove("native/licenses/LICENSE.mingw-w64")
                    self.assertRaises(SystemExit, build.audit_files, names, slim=slim, windows=True)


class MacTarget(unittest.TestCase):
    def test_deployment_target_is_passed_to_xcode_before_signing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.multiple(build, STAGE=root / "stage", OUTPUT=root / "out"), \
                    mock.patch.dict(os.environ, clear=True), \
                    mock.patch.object(build.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
                for slim, target in ((False, "15.7"), (True, "14.0")):
                    build.flet_build("macos", __version__, slim=slim, cross="x86_64")
                    env = run.call_args.kwargs["env"]
                    self.assertEqual(env["FLUTTER_XCODE_ARCHS"], "x86_64")
                    config = Path(env["XCODE_XCCONFIG_FILE"])
                    self.assertEqual(config.read_text().strip(), f"MACOSX_DEPLOYMENT_TARGET = {target}")
                    self.assertNotIn("XCODE_XCCONFIG_FILE", os.environ)

    def test_locked_cross_builds(self):
        for cpu, label in (("arm64", "arm64"), ("x86_64", "amd64")):
            self.assertEqual(build.arch(cpu), label)
            with tempfile.TemporaryDirectory() as tmp, mock.patch.object(macos_target, "ROOT", Path(tmp)):
                wheel = b"the other architecture"
                digest = hashlib.sha256(wheel).hexdigest()
                lock = (ROOT / "pixi.lock").read_text(encoding="utf-8")
                lock = re.sub(r"(?m)^  sha256: [0-9a-f]{64}$", f"  sha256: {digest}", lock)
                (Path(tmp) / "pixi.lock").write_text(lock)
                with mock.patch.object(anim_package.urllib.request, "urlopen", return_value=io.BytesIO(wheel)) as fetch:
                    self.assertEqual(macos_target.wheel(cpu), wheel)
                    self.assertIn(f"macosx_26_0_{cpu}.whl", fetch.call_args.args[0])
                    self.assertEqual(macos_target.wheel(cpu), wheel)
                    next((Path(tmp) / ".native/cache").glob("*.whl")).write_bytes(b"modified")
                    self.assertRaises(SystemExit, macos_target.wheel, cpu)
                    fetch.assert_called_once()


@unittest.skipIf(sys.platform == "win32", "Unix symlinks and permissions")
class UbuntuPackage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bundle = self.root / "app"
        self.bundle.mkdir()
        self.icon = Path(f"share/icons/hicolor/256x256/apps/{linux_deb.APP_ID}.png")
        (self.bundle / self.icon).parent.mkdir(parents=True)
        (self.bundle / self.icon).write_bytes(b"icon")

    def launcher(self, machine):
        program = self.bundle / "Fuwamado"
        program.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + machine.to_bytes(2, "little"))
        program.chmod(0o700)

    def test_desktop_entry_and_dependencies(self):
        for machine, cpu, name, other in ((62, "amd64", "fuwamado", "fuwamado-slim"), (183, "arm64", "fuwamado-slim", "fuwamado")):
            self.launcher(machine)
            stage = self.root / cpu
            linux_deb.stage(self.bundle, stage, cpu, __version__, slim=name.endswith("-slim"))
            info = (stage / "DEBIAN/control").read_text()
            for key, value in (("Package", name), ("Conflicts", other), ("Architecture", cpu), ("Version", __version__)):
                self.assertIn(f"{key}: {value}\n", info)
            self.assertIn("libgtk-layer-shell0", info)
            self.assertIn("zenity", info)
            self.assertIn("fonts-noto-cjk", info)
            self.assertTrue((stage / "usr/bin/fuwamado").samefile(stage / "opt/fuwamado/Fuwamado"))
            self.assertEqual((stage / "usr/bin/fuwamado").stat().st_mode & 0o777, 0o755)
            self.assertEqual((self.bundle / "Fuwamado").stat().st_mode & 0o777, 0o700)
            desktop = next((stage / "usr/share/applications").glob("*.desktop")).read_text(encoding="utf-8")
            self.assertIn("Exec=/opt/fuwamado/Fuwamado", desktop)
            self.assertEqual((stage / "usr" / self.icon).read_bytes(), b"icon")

    def test_refuse_wrong_arch_or_an_external_link(self):
        self.launcher(62)
        self.assertRaises(ValueError, linux_deb.stage, self.bundle, self.root / "wrong", "arm64", __version__, slim=False)
        (self.bundle / "private").symlink_to(ROOT / "app/icon.png")
        self.assertRaises(ValueError, linux_deb.stage, self.bundle, self.root / "linked", "amd64", __version__, slim=False)


@unittest.skipUnless(cubism.uses_bundled() and spine.uses_bundled(), "needs the desktop wheel")
class Staging(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.stage = self.root / "stage"

    def files(self, slim):
        converter = self.root / build.CONVERTER.name
        converter.touch()
        (self.root / "font.woff2").touch()
        with mock.patch.multiple(build, CONVERTER=converter, STAGE=self.stage), \
                mock.patch.object(build.web_fonts, "names", return_value=["font.woff2"]), \
                mock.patch.object(build.web_fonts, "ensure", return_value=self.root):
            build.stage(__version__, slim=slim)
        manifest = tomllib.loads((self.stage / "pyproject.toml").read_text(encoding="utf-8"))
        deps = manifest["project"]["dependencies"]
        info = manifest["tool"]["flet"].get("macos", {}).get("info", {})
        self.assertEqual("NSLocalNetworkUsageDescription" in info, not slim)
        self.assertTrue(any(anim_package.PORTABLE in dep for dep in deps))
        self.assertEqual(any(dep.startswith("flet-web") for dep in deps), not slim)
        with mock.patch.object(runtimes, "ROOT", self.stage), mock.patch.object(runtimes, "is_packaged", return_value=True):
            self.assertEqual(runtimes.demo_model(), (self.stage / "native/examples/lumi/lumi.json").resolve())
        return ["app/" + p.relative_to(self.stage).as_posix() for p in self.stage.rglob("*") if p.is_file()]

    def test_standard(self):
        names = [*self.files(slim=False), "site-packages/flet_web/web/index.html"]
        with mock.patch.object(build.web_fonts, "names", return_value=["font.woff2"]):
            build.audit_files(names, slim=False)
            for suffix in ("LICENSE.cubism-core.md", "lumi.png", "LICENSE.spine-runtimes", "font.woff2", "web/index.html"):
                with self.subTest(suffix):
                    self.assertRaises(SystemExit, build.audit_files, [n for n in names if not n.endswith(suffix)], slim=False)
            for extra in ("native/cubism/" + cubism.CORE, "flet_anim/_runtimes/spine/file", "flet_web/web/pyodide/python",
                          "app/dev.JKS", r"files\.models\test.json", "app/debug.MOC3", "staged/spineboy.skel.bytes", "app/.env"):
                self.assertRaises(SystemExit, build.audit_files, [*names, extra], slim=False)

    def test_slim(self):
        names = self.files(slim=True)
        build.audit_files([n.replace("/", "\\") for n in names], slim=True)
        for extra in ("other/" + cubism.CORE, "native/cubism/source.txt", "native/webfonts/font.woff2", "flet_web/web/index.html"):
            self.assertRaises(SystemExit, build.audit_files, [*names, extra], slim=True)

    def test_missing_wheel_record_stops_staging(self):
        dist = mock.Mock(version=anim_package.ANIM_VERSION, files=[])
        with mock.patch.object(anim_package.metadata, "distribution", return_value=dist):
            with self.assertRaisesRegex(SystemExit, "does not match"):
                anim_package.stage_runtimes(self.stage, slim=False)


if __name__ == "__main__":
    unittest.main()
