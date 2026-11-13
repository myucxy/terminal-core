#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build verified, binary-only iOS terminal-core artifacts using local tools."""

import argparse
import hashlib
import json
import os
import pathlib
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional


TOOLCHAIN = "1.97.1"
MINIMUM_IOS = "17.0"
FRAMEWORK_NAME = "TermLinkTerminalCore"
FRAMEWORK_RELATIVE = pathlib.Path("native/terminal-core/ios/TermLinkTerminalCore.xcframework")
REPOSITORY = "git@github.com:myucxy/terminal-core.git"
TARGETS = (
    ("aarch64-apple-ios", "iphoneos"),
    ("aarch64-apple-ios-sim", "iphonesimulator"),
    ("x86_64-apple-ios", "iphonesimulator"),
)
XCRUN = "/usr/bin/xcrun"
XCODEBUILD = "/usr/bin/xcodebuild"


class BuildError(RuntimeError):
    pass


@dataclass(frozen=True)
class SourceState:
    revision: str
    dirty: bool
    fingerprint: str
    status_sha256: str


@dataclass(frozen=True)
class BuildStep:
    arguments: List[str]
    log_name: str
    target: Optional[str] = None
    sdk: Optional[str] = None


def file_sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def git_output(source: pathlib.Path, arguments: List[str]) -> bytes:
    result = subprocess.run(["git", "-C", str(source)] + arguments,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise BuildError("Cannot inspect source Git checkout: " + " ".join(arguments))
    return result.stdout


def source_fingerprint(source: pathlib.Path, names: Iterable[bytes]) -> str:
    """Hash all nonignored source names and bytes, including deleted-file markers."""
    digest = hashlib.sha256()
    for name in sorted(set(names)):
        if not name:
            continue
        relative = pathlib.PurePosixPath(os.fsdecode(name))
        if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
            raise BuildError("Invalid source path in Git inventory")
        path = source.joinpath(*relative.parts)
        if path.is_symlink():
            raise BuildError("Source symbolic links are not accepted: " + str(relative))
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        if not path.exists():
            digest.update(b"\x00MISSING")
        elif path.is_file():
            digest.update(b"\x00FILE")
            digest.update(bytes.fromhex(file_sha256(path)))
        else:
            raise BuildError("Source inventory contains a non-file: " + str(relative))
    return digest.hexdigest()


def inspect_source(source: pathlib.Path) -> SourceState:
    top = pathlib.Path(os.fsdecode(git_output(source, ["rev-parse", "--show-toplevel"])).strip()).resolve()
    if top != source:
        raise BuildError("--source-root must be the independent core repository root")
    revision = git_output(source, ["rev-parse", "--verify", "HEAD"]).decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise BuildError("Core Git revision is invalid")
    status = git_output(source, ["status", "--porcelain=v1", "-z", "--untracked-files=normal"])
    names = git_output(source, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"]).split(b"\x00")
    return SourceState(revision, bool(status), source_fingerprint(source, names),
                       hashlib.sha256(status).hexdigest())


def validate_output_location(source: pathlib.Path, output: pathlib.Path, ignored: bool = False) -> None:
    if output.exists() or output.is_symlink():
        raise BuildError("Output must be a new directory; existing outputs are never overwritten")
    if output == source:
        raise BuildError("Output cannot be the source directory")
    if output.is_relative_to(source):
        relative = output.relative_to(source)
        if ".git" in relative.parts or not ignored:
            raise BuildError("Output inside source must be Git-ignored and outside .git")


def validate_version(output: str, tool: str) -> None:
    if not re.match(r"^" + re.escape(tool) + r" " + re.escape(TOOLCHAIN) + r"(?:\s|$)", output.strip()):
        raise BuildError(tool + " must be exactly " + TOOLCHAIN)


def build_environment(cargo: pathlib.Path, inherited: Dict[str, str], sdkroot: Optional[str] = None) -> Dict[str, str]:
    env = dict(inherited)
    env["PATH"] = str(cargo.parent) + os.pathsep + inherited.get("PATH", "")
    env["RUSTC"] = str(cargo.parent / "rustc")
    env["IPHONEOS_DEPLOYMENT_TARGET"] = MINIMUM_IOS
    if sdkroot is not None:
        env["SDKROOT"] = sdkroot
    return env


def command_plan(cargo: pathlib.Path, output: pathlib.Path) -> List[BuildStep]:
    target_dir = str(output / "target")
    steps = [BuildStep([str(cargo), "test", "--workspace", "--all-targets", "--all-features", "--locked", "--offline",
                        "--target-dir", target_dir], "host-tests.log")]
    for target, sdk in TARGETS:
        steps.append(BuildStep([str(cargo), "rustc", "-p", "termlink-terminal-ffi", "--release",
                                "--locked", "--offline", "--target", target, "--target-dir", target_dir,
                                "--", "--print", "native-static-libs"], target + ".log", target, sdk))
    return steps


def run_logged(arguments: List[str], source: pathlib.Path, environment: Dict[str, str], log: pathlib.Path) -> str:
    print("Running: " + shlex.join(arguments), flush=True)
    with log.open("xb") as handle:
        result = subprocess.run(arguments, cwd=str(source), env=environment,
                                stdout=handle, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise BuildError("Command failed (exit {}); inspect {}".format(result.returncode, log))
    return log.read_text(encoding="utf-8", errors="replace")


def native_static_libraries(output: str) -> List[str]:
    matches = re.findall(r"native-static-libs:[ \t]*([^\r\n]*)", output)
    if not matches:
        raise BuildError("Rust did not report native-static-libs")
    return shlex.split(matches[-1])


def framework_plist(simulator: bool) -> Dict[str, object]:
    return {
        "CFBundleExecutable": FRAMEWORK_NAME,
        "CFBundleIdentifier": "dev.termlink.terminalcore",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": FRAMEWORK_NAME,
        "CFBundlePackageType": "FMWK",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "1",
        "CFBundleSupportedPlatforms": ["iPhoneSimulator" if simulator else "iPhoneOS"],
        "DTPlatformName": "iphonesimulator" if simulator else "iphoneos",
        "MinimumOSVersion": MINIMUM_IOS,
    }


def create_framework(directory: pathlib.Path, header: pathlib.Path, simulator: bool) -> pathlib.Path:
    if header.is_symlink() or not header.is_file():
        raise BuildError("Core header must be a regular source file")
    framework = directory / (FRAMEWORK_NAME + ".framework")
    (framework / "Headers").mkdir(parents=True, exist_ok=False)
    (framework / "Modules").mkdir()
    shutil.copyfile(str(header), str(framework / "Headers" / "termlink_terminal.h"))
    (framework / "Modules" / "module.modulemap").write_text(
        'framework module TermLinkTerminalCore {\n    umbrella header "termlink_terminal.h"\n    export *\n    module * { export * }\n}\n',
        encoding="utf-8")
    with (framework / "Info.plist").open("xb") as handle:
        plistlib.dump(framework_plist(simulator), handle, sort_keys=True)
    return framework


def artifact_records(output: pathlib.Path, framework: pathlib.Path) -> List[Dict[str, object]]:
    if framework.is_symlink() or not framework.is_dir():
        raise BuildError("XCFramework must be a regular directory")
    records = []
    for path in sorted(framework.rglob("*")):
        if path.is_symlink():
            raise BuildError("Artifact symbolic links are not accepted: " + str(path))
        if path.is_file():
            records.append({"platform": "ios", "path": path.relative_to(output).as_posix(),
                            "size": path.stat().st_size, "sha256": file_sha256(path)})
        elif not path.is_dir():
            raise BuildError("Artifact is not a regular file/directory: " + str(path))
    if not records or not (framework / "Info.plist").is_file():
        raise BuildError("XCFramework output is incomplete")
    return records


def lock_metadata(state: SourceState, artifacts: List[Dict[str, object]]) -> Dict[str, object]:
    names = set()
    if not artifacts:
        raise BuildError("An iOS lock requires artifact records")
    for artifact in artifacts:
        name = str(artifact.get("path", ""))
        relative = pathlib.PurePosixPath(name)
        if (artifact.get("platform") != "ios" or relative.is_absolute() or ".." in relative.parts
                or not name.startswith(FRAMEWORK_RELATIVE.as_posix() + "/") or name in names
                or not re.fullmatch(r"[0-9a-f]{64}", str(artifact.get("sha256", "")))
                or not isinstance(artifact.get("size"), int) or artifact["size"] < 0):
            raise BuildError("Invalid or duplicate iOS artifact record")
        names.add(name)
    return {"schema_version": 2, "repository": REPOSITORY, "revision": state.revision,
            "source_dirty": state.dirty, "toolchain": TOOLCHAIN, "artifacts": artifacts}


def write_json(path: pathlib.Path, value: Dict[str, object]) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write("\n")


def build(source: pathlib.Path, cargo: pathlib.Path, output: pathlib.Path, development: bool) -> None:
    if sys.platform != "darwin":
        raise BuildError("iOS artifacts require macOS with Xcode")
    if not cargo.is_absolute() or not cargo.is_file() or not os.access(str(cargo), os.X_OK):
        raise BuildError("--cargo must be an absolute executable path")
    rustc = cargo.parent / "rustc"
    if not rustc.is_file() or not os.access(str(rustc), os.X_OK):
        raise BuildError("rustc must exist beside the explicitly selected cargo")
    if not all(pathlib.Path(tool).is_file() for tool in (XCRUN, XCODEBUILD)):
        raise BuildError("Xcode command-line tools are missing")
    if not (source / "crates/termlink-terminal-ffi/Cargo.toml").is_file():
        raise BuildError("--source-root is not the terminal-core checkout")
    ignored = False
    if output.is_relative_to(source) and output != source:
        relative = output.relative_to(source).as_posix() + "/"
        result = subprocess.run(["git", "-C", str(source), "check-ignore", "-q", "--", relative], check=False)
        if result.returncode not in (0, 1):
            raise BuildError("Cannot verify the output ignore rule")
        ignored = result.returncode == 0
    validate_output_location(source, output, ignored)
    driver = pathlib.Path(__file__).resolve()
    driver_hash = file_sha256(driver)
    before = inspect_source(source)
    if before.dirty and not development:
        raise BuildError("Source is dirty; commit it first or explicitly use --development")
    output.mkdir(parents=True, exist_ok=False)
    logs = output / "logs"
    logs.mkdir()
    environment = build_environment(cargo, dict(os.environ))
    validate_version(run_logged([str(cargo), "--version"], source, environment, logs / "cargo-version.log"), "cargo")
    validate_version(run_logged([str(rustc), "--version"], source, environment, logs / "rustc-version.log"), "rustc")
    xcode = run_logged([XCODEBUILD, "-version"], source, environment, logs / "xcode-version.log").strip()
    sdks = {}
    for sdk in ("iphoneos", "iphonesimulator"):
        sdkroot = run_logged([XCRUN, "--sdk", sdk, "--show-sdk-path"], source, environment,
                             logs / (sdk + "-sdk.log")).strip()
        if not pathlib.Path(sdkroot).is_absolute() or not pathlib.Path(sdkroot).is_dir():
            raise BuildError("Xcode returned an invalid SDK path")
        sdks[sdk] = sdkroot
    static_libraries = {}
    for step in command_plan(cargo, output):
        step_env = build_environment(cargo, dict(os.environ), sdks[step.sdk]) if step.sdk else environment
        log = run_logged(step.arguments, source, step_env, logs / step.log_name)
        if step.target:
            static_libraries[step.target] = native_static_libraries(log)
    header = source / "include/termlink_terminal.h"
    device = create_framework(output / "staging/iphoneos", header, False)
    simulator = create_framework(output / "staging/iphonesimulator", header, True)
    archives = {target: output / "target" / target / "release/libtermlink_terminal_ffi.a" for target, _ in TARGETS}
    for archive in archives.values():
        if archive.is_symlink() or not archive.is_file():
            raise BuildError("Expected static library is missing: " + str(archive))
    shutil.copyfile(str(archives["aarch64-apple-ios"]), str(device / FRAMEWORK_NAME))
    run_logged([XCRUN, "lipo", "-create", str(archives["aarch64-apple-ios-sim"]),
                str(archives["x86_64-apple-ios"]), "-output", str(simulator / FRAMEWORK_NAME)],
               source, environment, logs / "simulator-lipo.log")
    framework = output / FRAMEWORK_RELATIVE
    framework.parent.mkdir(parents=True, exist_ok=False)
    run_logged([XCODEBUILD, "-create-xcframework", "-framework", str(device), "-framework", str(simulator),
                "-output", str(framework)], source, environment, logs / "create-xcframework.log")
    artifacts = artifact_records(output, framework)
    after = inspect_source(source)
    if after != before or file_sha256(driver) != driver_hash:
        raise BuildError("Source revision, status, contents or build driver changed; no completion lock was written")
    write_json(output / "build-info.json", {
        "source_root": str(source), "revision": before.revision, "source_dirty": before.dirty,
        "source_fingerprint_sha256": before.fingerprint, "source_status_sha256": before.status_sha256,
        "toolchain": TOOLCHAIN, "cargo": str(cargo), "rustc": str(rustc), "xcode": xcode,
        "driver": {"path": str(driver), "sha256": driver_hash},
        "minimum_ios": MINIMUM_IOS, "sdk_roots": sdks,
        "targets": [target for target, _ in TARGETS], "native_static_libs": static_libraries,
        "host_tests": "passed",
    })
    # The lock is the final success marker. Any earlier failure leaves logs but no usable lock.
    temporary_lock = output / ".terminal-core.lock.json.tmp"
    write_json(temporary_lock, lock_metadata(before, artifacts))
    temporary_lock.replace(output / "terminal-core.lock.json")
    print("Built iOS XCFramework for revision {} (source_dirty={}) at {}".format(
        before.revision, str(before.dirty).lower(), output), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent.parent)
    parser.add_argument("--cargo", type=pathlib.Path, required=True, help="Absolute path to Cargo 1.97.1; rustc must be beside it")
    parser.add_argument("--output", type=pathlib.Path, required=True, help="New output directory, never overwritten")
    parser.add_argument("--development", action="store_true", help="Allow, and truthfully record, a dirty source checkout")
    args = parser.parse_args()
    try:
        if args.output.is_symlink():
            raise BuildError("Output must be a new directory, not a symbolic link")
        build(args.source_root.resolve(), args.cargo, args.output.absolute().resolve(), args.development)
    except (BuildError, OSError, ValueError) as error:
        print("error: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
