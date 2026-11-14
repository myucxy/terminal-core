#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise CMake's actual host tool selection without an NDK or compilation."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from build_android import validate_elf

SOURCE = Path(__file__).resolve().parents[1] / "android/jni/CMakeLists.txt"


class HostTools(unittest.TestCase):
    def test_elf_rejects_partial_page_alignment_and_undefined_jni(self):
        valid = "  LOAD 0x0 0x0 0x0 0x100 0x100 R E 0x4000\n  LOAD 0x100 0x4100 0x4100 0x100 0x100 RW 0x4000\n  70: 000063dd0 596 FUNC GLOBAL DEFAULT 14 JNI_OnLoad\n"
        validate_elf(valid)
        for invalid in (valid.replace("RW 0x4000", "RW 0x1000"), valid.replace("DEFAULT 14", "DEFAULT UND"),
                        valid.replace("R E 0x4000", "R E 0x6000"), valid.split("  70:")[0],
                        "70: 000063dd0 596 FUNC GLOBAL DEFAULT 14 JNI_OnLoad"):
            with self.subTest(facts=invalid), self.assertRaises(ValueError):
                validate_elf(invalid)

    def test_all_abis_on_posix_and_windows_hosts(self):
        text = SOURCE.read_text()
        start = text.index('if(ANDROID_ABI STREQUAL "arm64-v8a")')
        end = text.index('set(RUST_TARGET_DIR', start)
        selection = text[start:end]
        compilers = {
            "arm64-v8a": "aarch64-linux-android26-clang",
            "armeabi-v7a": "armv7a-linux-androideabi26-clang",
            "x86": "i686-linux-android26-clang",
            "x86_64": "x86_64-linux-android26-clang",
        }
        with tempfile.TemporaryDirectory(prefix="termlink-cmake-host-") as temp:
            root = Path(temp)
            for windows in [False, True]:
                for abi, name in compilers.items():
                    with self.subTest(windows=windows, abi=abi):
                        bin_path = root / ("windows" if windows else "posix") / abi / "bin"
                        bin_path.mkdir(parents=True)
                        linker = bin_path / (name + (".cmd" if windows else ""))
                        rustc = bin_path / ("rustc.exe" if windows else "rustc")
                        linker.touch(); rustc.touch()
                        script = root / "select.cmake"
                        script.write_text(
                            f'set(CMAKE_HOST_WIN32 {"TRUE" if windows else "FALSE"})\n'
                            f'set(ANDROID_ABI "{abi}")\n'
                            f'set(CMAKE_C_COMPILER "{bin_path}/clang")\n'
                            f'set(TERMLINK_CARGO "{bin_path}/cargo")\n' + selection +
                            f'if(NOT RUST_LINKER STREQUAL "{linker}" OR NOT RUSTC STREQUAL "{rustc}")\n'
                            'message(FATAL_ERROR "Incorrect host tool selection")\nendif()\n'
                        )
                        subprocess.run(["cmake", "-P", str(script)], check=True, capture_output=True)
                        linker.unlink()
                        missing = subprocess.run(["cmake", "-P", str(script)], capture_output=True, text=True)
                        self.assertNotEqual(missing.returncode, 0)
                        self.assertIn("Missing pinned host build tool", missing.stderr)


if __name__ == "__main__":
    unittest.main()
