#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build four Android JNI libraries from an explicit core checkout and installed tools."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys

ABIS = ("arm64-v8a", "armeabi-v7a", "x86", "x86_64")


def capture(command, source):
    return subprocess.check_output(command, cwd=source, text=True).strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_identity(source):
    return {"revision": capture(["git", "rev-parse", "HEAD"], source),
            "source_dirty": bool(capture(["git", "status", "--porcelain", "--untracked-files=normal"], source))}


def source_fingerprint(source):
    files = [source / name for name in ("Cargo.toml", "Cargo.lock", "rust-toolchain.toml", ".cargo/config.toml")]
    for folder in ("crates", "include", "android/jni"):
        files.extend(path for path in (source / folder).rglob("*") if path.is_file())
    return {path.relative_to(source).as_posix(): digest(path) for path in sorted(files)}


def validate_elf(facts):
    loads = [line.split() for line in facts.splitlines() if line.lstrip().startswith("LOAD ")]
    if not loads or any(int(fields[-1], 0) < 16384 or int(fields[-1], 0) & (int(fields[-1], 0) - 1) for fields in loads):
        raise ValueError("Every ELF LOAD segment must have at least 16 KiB alignment")
    if not re.search(r"^\s*\d+:\s+\S+\s+\d+\s+FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+JNI_OnLoad\s*$", facts, re.MULTILINE):
        raise ValueError("A defined public JNI_OnLoad export is required")


def build(args):
    source, output = args.source_root.resolve(), args.output.absolute()
    for tool in (args.cargo, args.cmake, args.ninja):
        if not tool.is_absolute() or not tool.is_file():
            raise ValueError("Explicit installed tool paths are required")
    if output.exists() or output.is_relative_to(source):
        raise ValueError("Use a new output directory outside the source repository")
    for tool in (args.cargo, args.cargo.with_name("rustc.exe" if sys.platform == "win32" else "rustc")):
        name = tool.stem
        if not re.match(r"^" + name + r" 1\.97\.1(?:\s|$)", capture([str(tool), "--version"], source)):
            raise ValueError("Rust/Cargo 1.97.1 is required")
    ndk = args.ndk.resolve()
    if "Pkg.Revision = 27.0.12077973" not in (ndk / "source.properties").read_text():
        raise ValueError("NDK 27.0.12077973 is required")
    host = {"darwin": "darwin-x86_64", "linux": "linux-x86_64", "win32": "windows-x86_64"}[sys.platform]
    suffix = ".exe" if sys.platform == "win32" else ""
    readelf = ndk / "toolchains/llvm/prebuilt" / host / "bin" / ("llvm-readelf" + suffix)
    strip = readelf.with_name("llvm-strip" + suffix)
    if not readelf.is_file() or not strip.is_file():
        raise ValueError("NDK host tools are missing")
    identity = source_identity(source)
    fingerprint = source_fingerprint(source)
    if identity["source_dirty"] and not args.development:
        raise ValueError("Core checkout is dirty; explicitly use --development")
    project = args.cmake_project.resolve() if args.cmake_project else source / "android/jni"
    if (project / "termlink_terminal_jni.cpp").read_bytes() != (source / "android/jni/termlink_terminal_jni.cpp").read_bytes():
        raise ValueError("Host adapter must compile the exact selected JNI source")
    output.mkdir(parents=True, mode=0o700)
    materials = output / "build-materials"
    materials.mkdir()
    for name in ("CMakeLists.txt", "termlink_terminal_jni.cpp"):
        shutil.copyfile(project / name, materials / name)
    shutil.copyfile(Path(__file__), materials / "build_android.py")
    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith(("RUSTFLAGS", "RUSTC_", "CARGO_ENCODED_RUSTFLAGS", "CARGO_TARGET_", "CARGO_PROFILE_")):
            env.pop(key)
    env.update({"PATH": str(args.cargo.parent) + os.pathsep + env.get("PATH", ""),
                "CARGO_HOME": str(args.cargo_home.resolve()), "CARGO_NET_OFFLINE": "true", "CARGO_BUILD_JOBS": "3"})
    artifacts = []
    for abi in ABIS:
        work = output / "build" / abi
        destination = output / "native/terminal-core/android" / abi
        destination.mkdir(parents=True)
        commands = [[str(args.cmake), "-S", str(materials), "-B", str(work), "-G", "Ninja",
                     "-DCMAKE_MAKE_PROGRAM=" + str(args.ninja),
                     "-DCMAKE_TOOLCHAIN_FILE=" + str(ndk / "build/cmake/android.toolchain.cmake"),
                     "-DANDROID_ABI=" + abi, "-DANDROID_PLATFORM=android-26", "-DANDROID_NDK=" + str(ndk),
                     "-DTERMLINK_TERMINAL_CORE_ROOT=" + str(source), "-DTERMLINK_CARGO=" + str(args.cargo),
                     "-DTERMLINK_JNI_OUTPUT_DIR=" + str(destination), "-DCMAKE_BUILD_TYPE=Release"],
                    [str(args.cmake), "--build", str(work), "--target", "termlink_terminal_jni", "--parallel", "3"]]
        with (output / (abi + ".log")).open("x") as log:
            for command in commands:
                subprocess.run(command, cwd=source, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
        binary = destination / "libtermlink_terminal_jni.so"
        subprocess.run([str(strip), "--strip-unneeded", str(binary)], check=True)
        facts = capture([str(readelf), "-h", "-l", "-d", "--dyn-syms", "--wide", str(binary)], source)
        (output / (abi + "-elf.txt")).write_text(facts)
        validate_elf(facts)
        artifacts.append({"platform": "android", "path": binary.relative_to(output).as_posix(),
                          "size": binary.stat().st_size, "sha256": digest(binary)})
    if source_identity(source) != identity or source_fingerprint(source) != fingerprint:
        raise ValueError("Core source state changed during build")
    info = {"schema": 1, **identity, "toolchain": "1.97.1", "ndk": "27.0.12077973", "android_api": 26,
            "artifacts": artifacts, "host_adapter_sha256": digest(materials / "CMakeLists.txt"),
            "jni_source_sha256": digest(materials / "termlink_terminal_jni.cpp"),
            "source_fingerprint": fingerprint,
            "scope": "Android only; not the five-artifact Windows/Android import lock"}
    (output / "android-build-info.json").write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps({"output": str(output), **identity, "libraries": len(artifacts)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cargo", type=Path, required=True)
    parser.add_argument("--cargo-home", type=Path, required=True)
    parser.add_argument("--ndk", type=Path, required=True)
    parser.add_argument("--cmake", type=Path, required=True)
    parser.add_argument("--ninja", type=Path, required=True)
    parser.add_argument("--cmake-project", type=Path, help="Explicit host adapter; JNI C++ bytes must match the source revision")
    parser.add_argument("--development", action="store_true")
    build(parser.parse_args())


if __name__ == "__main__":
    main()
