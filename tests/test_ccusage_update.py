import base64
import contextlib
import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_ccfleet import app


class EngineUpdateTests(unittest.TestCase):
    def setUp(self):
        scope = contextlib.ExitStack()
        self.addCleanup(scope.close)
        self.scope = scope
        self.root = Path(scope.enter_context(tempfile.TemporaryDirectory()))
        scope.enter_context(patch.object(app, "STATE_PATH", str(self.root / "state.json")))
        scope.enter_context(patch.dict(os.environ))
        os.environ.pop("CCFLEET_CCUSAGE", None)
        self.release = {"name": "ccusage", "version": "20.1.2",
                        "optionalDependencies": {"@ccusage/ccusage-linux-arm64": "20.1.2"}}
        (self.root / "fleet.json").write_text(json.dumps({"autoUpdateCcusage": True}))

    def test_fleet_preference_and_local_override(self):
        with patch.object(app, "check_ccusage_update") as check:
            app.maybe_update_ccusage({}, self.root)
            app.maybe_update_ccusage({"autoUpdateCcusage": False}, self.root)
            (self.root / "fleet.json").unlink()
            app.maybe_update_ccusage({}, self.root)
            app.maybe_update_ccusage({"autoUpdateCcusage": True}, self.root)
            os.environ["CCFLEET_CCUSAGE"] = "pinned-engine"
            app.maybe_update_ccusage({"autoUpdateCcusage": True}, self.root)
            self.assertEqual(check.call_count, 2)
        with self.assertRaises(ValueError):
            app.validate_settings({"autoUpdateCcusage": "false"})

    def test_upload_only_and_current_engines_avoid_install(self):
        with patch.object(app, "npm_metadata", return_value=self.release) as registry, \
                patch.object(app, "install_ccusage_binary") as install:
            with patch.object(app, "which_ccusage", return_value=None):
                app.check_ccusage_update()
            registry.assert_not_called()
            with patch.object(app, "which_ccusage", return_value="engine"), \
                    patch.object(app, "ccusage_version", return_value="21.0.0"):
                app.check_ccusage_update()
                app.check_ccusage_update()
            registry.assert_called_once()
            install.assert_not_called()

    def test_offline_check_retries_after_an_hour_and_preserves_sync(self):
        with patch.object(app, "which_ccusage", return_value="legacy"), \
                patch.object(app, "npm_metadata", side_effect=OSError("offline")) as registry, \
                patch.object(app.time, "time", return_value=1000) as clock, \
                contextlib.redirect_stderr(io.StringIO()) as log:
            app.maybe_update_ccusage({}, self.root)
            clock.return_value = 4599
            app.maybe_update_ccusage({}, self.root)
            self.assertEqual(registry.call_count, 1)
            clock.return_value = 4600
            app.maybe_update_ccusage({}, self.root)
            self.assertEqual(registry.call_count, 2)
            self.assertIn("deferred", log.getvalue())

    def test_sudo_sync_delegates_the_update_to_the_invoking_user(self):
        with patch.object(app, "SUDO_OWNER", object()), patch.object(app, "which_ccusage", return_value="engine"), \
                patch.object(app, "as_owner", return_value={"user": 123}), \
                patch.object(app.subprocess, "run") as child, patch.object(app, "npm_metadata") as registry:
            app.maybe_update_ccusage({}, self.root)
        self.assertEqual(child.call_args.args[0][-1], "--check-ccusage-update")
        self.assertEqual(child.call_args.kwargs["user"], 123)
        registry.assert_not_called()

    def stage_package(self, payload, valid_digest=True, archive_name="package/bin/ccusage",
                      system="Linux", machine="aarch64", target="linux-arm64"):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as tar:
            member = tarfile.TarInfo(archive_name)
            member.size = len(payload)
            tar.addfile(member, io.BytesIO(payload))
        contents = out.getvalue()
        integrity = hashlib.sha512(contents if valid_digest else b"wrong").digest()
        name = "ccusage-" + target
        package = "@ccusage/" + name
        self.release["optionalDependencies"] = {package: "20.1.2"}
        metadata = {"name": package, "version": "20.1.2", "dist": {
            "tarball": "https://registry.npmjs.org/" + package + "/-/" + name + "-20.1.2.tgz",
            "integrity": "sha512-" + base64.b64encode(integrity).decode()}}
        self.scope.enter_context(patch.object(app.platform, "system", return_value=system))
        self.scope.enter_context(patch.object(app.platform, "machine", return_value=machine))
        self.scope.enter_context(patch.object(app, "npm_metadata",
            side_effect=lambda key: self.release if key == "ccusage/latest" else metadata))
        self.scope.enter_context(patch.object(app, "urlopen", side_effect=lambda *a, **k: io.BytesIO(contents)))

    def test_windows_package_selects_and_probes_the_exe(self):
        self.stage_package(b"fixture", archive_name="package/bin/ccusage.exe",
                           system="Windows", machine="AMD64", target="win32-x64")
        dest = self.root / "engine" / "ccusage.exe"
        with patch.object(app, "managed_ccusage", return_value=str(dest)), patch.object(
                app.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "ccusage 20.1.2")) as probe:
            app.install_ccusage_binary("20.1.2", self.release)
        self.assertEqual(Path(probe.call_args.args[0][0]).name, "ccusage.exe")
        self.assertEqual(dest.read_bytes(), b"fixture")

    @unittest.skipIf(os.name == "nt", "fixture binaries are POSIX shell scripts")
    def test_old_engine_updates_atomically_and_version_cache_follows(self):
        legacy = self.root / "ccusage"
        legacy.write_text("#!/bin/sh\necho 20.0.17\n")
        legacy.chmod(0o755)
        os.environ["PATH"] = str(self.root) + os.pathsep + os.environ["PATH"]
        self.stage_package(b"#!/bin/sh\necho 20.1.2\n")
        self.assertEqual(app.ccusage_version(), "20.0.17")
        with contextlib.redirect_stdout(io.StringIO()):
            app.maybe_update_ccusage({}, self.root)
        self.assertEqual(app.which_ccusage(), app.managed_ccusage())
        self.assertEqual(app.ccusage_version(), "20.1.2")
        os.environ["CCFLEET_CCUSAGE"] = str(legacy)
        self.assertEqual(app.ccusage_version(), "20.0.17")

    @unittest.skipIf(os.name == "nt", "fixture binaries are POSIX shell scripts")
    def test_corrupt_or_incompatible_download_keeps_last_working_binary(self):
        prior = Path(app.managed_ccusage())
        prior.parent.mkdir()
        prior.write_bytes(b"#!/bin/sh\necho 20.0.20\n")
        prior.chmod(0o755)
        for valid, name, expected in [(False, "package/bin/ccusage", "SHA-512"),
                                      (True, "../ccusage", "missing"), (True, "package/bin/ccusage", "version")]:
            with self.subTest(expected=expected):
                self.stage_package(b"#!/bin/sh\necho 19.0.0\n", valid, name)
                with self.assertRaisesRegex(ValueError, expected):
                    app.install_ccusage_binary("20.1.2", self.release)
                self.assertEqual(app.ccusage_version(), "20.0.20")
                self.assertEqual(list(prior.parent.iterdir()), [prior])
