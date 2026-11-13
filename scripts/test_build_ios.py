#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Pure planning, path and metadata tests; no Rust or Apple build is invoked."""

import hashlib
import pathlib
import plistlib
import tempfile
import unittest

import build_ios


class IOSBuildTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.source = self.root / "core"
        self.source.mkdir()

    def test_output_must_be_new_and_cannot_pollute_source(self):
        build_ios.validate_output_location(self.source, self.root / "new-output")
        with self.assertRaises(build_ios.BuildError):
            build_ios.validate_output_location(self.source, self.source)
        with self.assertRaises(build_ios.BuildError):
            build_ios.validate_output_location(self.source, self.source / "untracked-build")
        build_ios.validate_output_location(self.source, self.source / "dist/new-build", ignored=True)
        with self.assertRaises(build_ios.BuildError):
            build_ios.validate_output_location(self.source, self.source / ".git/new-build", ignored=True)
        existing = self.root / "existing"
        existing.mkdir()
        with self.assertRaises(build_ios.BuildError):
            build_ios.validate_output_location(self.source, existing)

    def test_existing_and_dangling_output_links_are_rejected(self):
        for name, target in (("existing-link", self.source), ("dangling-link", self.root / "absent")):
            link = self.root / name
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaises(build_ios.BuildError):
                build_ios.validate_output_location(self.source, link)

    def test_fingerprint_tracks_contents_names_missing_files_and_new_files(self):
        first = self.source / "first.rs"
        first.write_bytes(b"first\n")
        names = [b"first.rs", b"removed.rs"]
        baseline = build_ios.source_fingerprint(self.source, names)
        self.assertEqual(baseline, build_ios.source_fingerprint(self.source, reversed(names)))
        self.assertEqual(baseline, build_ios.source_fingerprint(self.source, names + [b"first.rs"]))
        first.write_bytes(b"changed\n")
        self.assertNotEqual(baseline, build_ios.source_fingerprint(self.source, names))
        first.write_bytes(b"first\n")
        (self.source / "removed.rs").write_bytes(b"")
        self.assertNotEqual(baseline, build_ios.source_fingerprint(self.source, names))
        self.assertNotEqual(baseline, build_ios.source_fingerprint(self.source, names + [b"new.rs"]))

    def test_fingerprint_rejects_traversal_links_and_nonfiles(self):
        for name in (b"../outside", b"/absolute"):
            with self.assertRaises(build_ios.BuildError):
                build_ios.source_fingerprint(self.source, [name])
        (self.source / "directory").mkdir()
        with self.assertRaises(build_ios.BuildError):
            build_ios.source_fingerprint(self.source, [b"directory"])
        (self.source / "link").symlink_to(self.root / "external")
        with self.assertRaises(build_ios.BuildError):
            build_ios.source_fingerprint(self.source, [b"link"])

    def test_streaming_hash_and_artifact_inventory_include_every_framework_file(self):
        output = self.root / "output"
        framework = output / build_ios.FRAMEWORK_RELATIVE
        (framework / "ios-arm64/TermLinkTerminalCore.framework/Headers").mkdir(parents=True)
        files = {
            framework / "Info.plist": b"plist",
            framework / "ios-arm64/TermLinkTerminalCore.framework/TermLinkTerminalCore": bytes(range(256)) * 1000,
            framework / "ios-arm64/TermLinkTerminalCore.framework/Headers/termlink_terminal.h": b"header\n",
        }
        for path, data in files.items():
            path.write_bytes(data)
        records = build_ios.artifact_records(output, framework)
        self.assertEqual(len(records), len(files))
        self.assertEqual([record["path"] for record in records], sorted(record["path"] for record in records))
        for record in records:
            data = files[output / record["path"]]
            self.assertEqual(record["platform"], "ios")
            self.assertEqual(record["size"], len(data))
            self.assertEqual(record["sha256"], hashlib.sha256(data).hexdigest())

    def test_artifact_inventory_rejects_symbolic_links_and_incomplete_root(self):
        output = self.root / "output"
        framework = output / build_ios.FRAMEWORK_RELATIVE
        framework.mkdir(parents=True)
        with self.assertRaises(build_ios.BuildError):
            build_ios.artifact_records(output, framework)
        (framework / "Info.plist").write_bytes(b"plist")
        (framework / "linked").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(build_ios.BuildError):
            build_ios.artifact_records(output, framework)

    def test_framework_wrapper_has_expected_header_module_and_platform_metadata(self):
        header = self.source / "termlink_terminal.h"
        header.write_bytes(b"/* core header */\n")
        for simulator, platform in ((False, "iPhoneOS"), (True, "iPhoneSimulator")):
            wrapper = build_ios.create_framework(self.root / platform, header, simulator)
            self.assertEqual((wrapper / "Headers/termlink_terminal.h").read_bytes(), header.read_bytes())
            module = (wrapper / "Modules/module.modulemap").read_text(encoding="utf-8")
            self.assertIn("framework module TermLinkTerminalCore", module)
            self.assertIn('umbrella header "termlink_terminal.h"', module)
            with (wrapper / "Info.plist").open("rb") as handle:
                info = plistlib.load(handle)
            self.assertEqual(info["CFBundleExecutable"], "TermLinkTerminalCore")
            self.assertEqual(info["CFBundlePackageType"], "FMWK")
            self.assertEqual(info["CFBundleSupportedPlatforms"], [platform])
            self.assertEqual(info["MinimumOSVersion"], "17.0")
            with self.assertRaises(FileExistsError):
                build_ios.create_framework(self.root / platform, header, simulator)

    def test_header_symbolic_links_are_not_packaged(self):
        actual = self.source / "actual.h"
        actual.write_bytes(b"header")
        link = self.source / "linked.h"
        link.symlink_to(actual)
        with self.assertRaises(build_ios.BuildError):
            build_ios.create_framework(self.root / "wrapper", link, False)

    def test_command_plan_tests_first_then_builds_exact_three_ios_targets_offline(self):
        cargo = pathlib.Path("/selected/toolchain/bin/cargo")
        output = self.root / "output"
        plan = build_ios.command_plan(cargo, output)
        self.assertEqual(len(plan), 4)
        self.assertEqual(plan[0].arguments[:5], [str(cargo), "test", "--workspace", "--all-targets", "--all-features"])
        self.assertIsNone(plan[0].target)
        self.assertEqual([step.target for step in plan[1:]], [
            "aarch64-apple-ios", "aarch64-apple-ios-sim", "x86_64-apple-ios"])
        self.assertEqual([step.sdk for step in plan[1:]], ["iphoneos", "iphonesimulator", "iphonesimulator"])
        for step in plan:
            self.assertEqual(step.arguments[0], str(cargo))
            self.assertIn("--locked", step.arguments)
            self.assertIn("--offline", step.arguments)
            self.assertEqual(step.arguments[step.arguments.index("--target-dir") + 1], str(output / "target"))
        for step in plan[1:]:
            self.assertIn("--release", step.arguments)
            self.assertEqual(step.arguments[-3:], ["--", "--print", "native-static-libs"])
            self.assertEqual(step.arguments[step.arguments.index("-p") + 1], "termlink-terminal-ffi")

    def test_environment_selects_sibling_rustc_and_preserves_process_settings(self):
        inherited = {"PATH": "/usr/bin:/bin", "CARGO_HOME": "/offline/cache", "CUSTOM": "keep", "SDKROOT": "/old/sdk"}
        cargo = pathlib.Path("/selected/toolchain/bin/cargo")
        env = build_ios.build_environment(cargo, inherited, "/selected/iphoneos.sdk")
        self.assertEqual(env["PATH"], "/selected/toolchain/bin:/usr/bin:/bin")
        self.assertEqual(env["RUSTC"], "/selected/toolchain/bin/rustc")
        self.assertEqual(env["IPHONEOS_DEPLOYMENT_TARGET"], "17.0")
        self.assertEqual(env["SDKROOT"], "/selected/iphoneos.sdk")
        self.assertEqual(env["CARGO_HOME"], inherited["CARGO_HOME"])
        self.assertEqual(env["CUSTOM"], "keep")
        self.assertEqual(inherited["SDKROOT"], "/old/sdk")

    def test_toolchain_version_is_exact(self):
        for tool in ("cargo", "rustc"):
            build_ios.validate_version(tool + " 1.97.1 (build metadata)\n", tool)
            for version in ("1.97.0", "1.97.10", "1.97.1-nightly", "1.98.0"):
                with self.assertRaises(build_ios.BuildError):
                    build_ios.validate_version(tool + " " + version, tool)

    def test_native_library_metadata_comes_from_rustc_output(self):
        self.assertEqual(build_ios.native_static_libraries("note: native-static-libs: -lSystem -lc -lm\n"),
                         ["-lSystem", "-lc", "-lm"])
        self.assertEqual(build_ios.native_static_libraries("note: native-static-libs: -lold\nnote: native-static-libs: -lnew\n"), ["-lnew"])
        with self.assertRaises(build_ios.BuildError):
            build_ios.native_static_libraries("Finished release profile")

    def test_lock_preserves_actual_dirty_revision_and_contains_only_ios_records(self):
        record = {"platform": "ios", "path": build_ios.FRAMEWORK_RELATIVE.as_posix() + "/Info.plist",
                  "size": 5, "sha256": "b" * 64}
        for dirty in (False, True):
            state = build_ios.SourceState("a" * 40, dirty, "c" * 64, "d" * 64)
            lock = build_ios.lock_metadata(state, [record])
            self.assertEqual(lock["schema_version"], 2)
            self.assertEqual(lock["revision"], state.revision)
            self.assertIs(lock["source_dirty"], dirty)
            self.assertEqual(lock["toolchain"], "1.97.1")
            self.assertEqual(lock["repository"], build_ios.REPOSITORY)
            self.assertEqual(lock["artifacts"], [record])
        state = build_ios.SourceState("a" * 40, False, "c" * 64, "d" * 64)
        for records in ([], [record, record], [dict(record, platform="windows")],
                        [dict(record, path="../escape")], [dict(record, sha256="invalid")]):
            with self.assertRaises(build_ios.BuildError):
                build_ios.lock_metadata(state, records)

    def test_json_metadata_never_overwrites_existing_file(self):
        path = self.root / "metadata.json"
        build_ios.write_json(path, {"key": "value"})
        expected = path.read_bytes()
        self.assertTrue(expected.endswith(b"\n"))
        with self.assertRaises(FileExistsError):
            build_ios.write_json(path, {"key": "replacement"})
        self.assertEqual(path.read_bytes(), expected)


if __name__ == "__main__":
    unittest.main()
