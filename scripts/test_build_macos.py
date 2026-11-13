#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Pure driver invariants; tests neither compile Rust nor contact any network."""
import hashlib
import io
import pathlib
import tarfile
import tempfile
import unittest
from unittest import mock

import build_macos as build


class MacOSBuildTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.repo = self.root / "core"
        self.repo.mkdir()

    def test_output_is_new_local_and_outside_repository(self):
        build.validate_paths(self.repo, self.root / "output")
        for path in (self.repo, self.repo / "output", pathlib.Path("relative"),
                     pathlib.Path("/Volumes/work/output")):
            with self.subTest(path=path), self.assertRaises(build.BuildError):
                build.validate_paths(self.repo, path)
        existing = self.root / "existing"
        existing.mkdir()
        with self.assertRaises(build.BuildError):
            build.validate_paths(self.repo, existing)

    def test_dangling_output_link_is_not_overwritten(self):
        link = self.root / "link"
        link.symlink_to(self.root / "absent")
        with self.assertRaises(build.BuildError):
            build.validate_paths(self.repo, link)

    def test_exact_rust_cargo_versions(self):
        for tool in ("cargo", "rustc"):
            build.require_version(tool + " 1.97.1 (hash date)", tool)
            for bad in (tool + " 1.97.10", tool + " 1.97.1-nightly", tool + " 1.98.0", "not-a-tool"):
                with self.subTest(tool=tool, bad=bad), self.assertRaises(build.BuildError):
                    build.require_version(bad, tool)

    def test_only_installed_macos_std_targets_are_selected(self):
        for target in ("aarch64-apple-ios", "x86_64-apple-ios", "aarch64-apple-darwin"):
            (self.root / "lib/rustlib" / target / "lib").mkdir(parents=True)
        self.assertEqual(build.available_targets(self.root), ["aarch64-apple-darwin"])
        (self.root / "lib/rustlib/x86_64-apple-darwin/lib").mkdir(parents=True)
        self.assertEqual(build.available_targets(self.root), list(build.TARGETS))

    def test_archive_paths_reject_traversal_links_and_case_collisions(self):
        build.validate_members([tarfile.TarInfo("src"), tarfile.TarInfo("src/lib.rs")])
        for path in ("../escape", "/absolute", "src/../escape", "src/./ambiguous", "src//ambiguous"):
            with self.subTest(path=path), self.assertRaises(build.BuildError):
                build.validate_members([tarfile.TarInfo(path)])
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE):
            member = tarfile.TarInfo("link")
            member.type = kind
            with self.assertRaises(build.BuildError):
                build.validate_members([member])
        with self.assertRaises(build.BuildError):
            build.validate_members([tarfile.TarInfo("src/a"), tarfile.TarInfo("SRC/A")])

    def test_source_fingerprint_covers_names_and_bytes_and_rejects_links(self):
        file = self.repo / "source.rs"
        file.write_bytes(b"original")
        before = build.fingerprint(self.repo)
        file.write_bytes(b"changed")
        self.assertNotEqual(build.fingerprint(self.repo), before)
        file.write_bytes(b"original")
        self.assertEqual(build.fingerprint(self.repo), before)
        file.rename(self.repo / "renamed.rs")
        self.assertNotEqual(build.fingerprint(self.repo), before)
        (self.repo / "linked").symlink_to(file)
        with self.assertRaises(build.BuildError):
            build.fingerprint(self.repo)

    def test_environment_sets_minimum_and_pinned_compiler_without_mutating_process(self):
        original = {"PATH": "/usr/bin:/bin", "RUSTFLAGS": "--cfg wrong", "CARGO_ENCODED_RUSTFLAGS": "wrong",
                    "RUSTC_WRAPPER": "/bad-wrapper", "RUSTC_BOOTSTRAP": "1", "CARGO_BUILD_TARGET": "other",
                    "CARGO_PROFILE_RELEASE_PANIC": "abort", "MACOSX_DEPLOYMENT_TARGET": "26.0",
                    "DYLD_LIBRARY_PATH": "/other", "IPHONEOS_DEPLOYMENT_TARGET": "17.0"}
        with mock.patch.dict(build.os.environ, original, clear=True):
            env = build.environment(pathlib.Path("/fixed/bin/cargo"), pathlib.Path("/offline"), "/SDK")
            self.assertEqual(dict(build.os.environ), original)
        self.assertEqual(env["RUSTC"], "/fixed/bin/rustc")
        self.assertEqual(env["CARGO_HOME"], "/offline")
        self.assertEqual(env["CARGO_NET_OFFLINE"], "true")
        self.assertEqual(env["MACOSX_DEPLOYMENT_TARGET"], "13.0")
        for key in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC_WRAPPER", "RUSTC_BOOTSTRAP",
                    "CARGO_BUILD_TARGET", "CARGO_PROFILE_RELEASE_PANIC", "DYLD_LIBRARY_PATH", "IPHONEOS_DEPLOYMENT_TARGET"):
            self.assertNotIn(key, env)
        for target in build.TARGETS:
            prefix = "CARGO_TARGET_" + target.upper().replace("-", "_")
            self.assertEqual(env[prefix + "_LINKER"], "/usr/bin/clang")
            self.assertEqual(env[prefix + "_RUSTFLAGS"], "-C link-arg=-mmacosx-version-min=13.0")

    def test_hash_and_artifact_records_bind_exact_bytes(self):
        path = self.root / "library.dylib"
        data = bytes(range(256)) * 1000
        path.write_bytes(data)
        result = build.record(path, self.root, platform="macos", target="aarch64-apple-darwin")
        self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(result["path"], "library.dylib")
        self.assertEqual(result["size"], len(data))
        self.assertEqual(result["platform"], "macos")
        link = self.root / "alias"
        link.symlink_to(path)
        with self.assertRaises(build.BuildError):
            build.record(link, self.root)

    def test_source_export_roundtrip_does_not_accept_special_entries(self):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            member = tarfile.TarInfo("src/lib.rs")
            member.size = 4
            archive.addfile(member, io.BytesIO(b"code"))
        stream.seek(0)
        with tarfile.open(fileobj=stream) as archive:
            build.validate_members(archive.getmembers())
            archive.extractall(self.repo)
        self.assertEqual((self.repo / "src/lib.rs").read_bytes(), b"code")


if __name__ == "__main__":
    unittest.main()
