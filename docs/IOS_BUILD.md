# macOS / iOS core 构建

本流程在独立 core 仓库构建原生依赖，应用仅消费二进制 XCFramework。构建与缓存放在 Mac 本地磁盘，不直接在 NAS 上编译。

## 工具与目标

- 固定 Rust / Cargo **1.97.1**，与仓库 `rust-toolchain.toml` 和 `Cargo.lock` 一致。
- Rustfmt、Clippy、macOS host 标准库，以及 `aarch64-apple-ios`、`aarch64-apple-ios-sim`、`x86_64-apple-ios` 标准库。
- Xcode 与设备/模拟器 SDK；本轮实测 Xcode 27.1 (27A9275)、SDK 27.1，部署下限 iOS 17.0。
- Python 3.9 或更高，仅使用标准库。

Windows 的 `D:\Dev` 安装路径不用于 Mac。本轮将官方固定版本组件按官方清单 SHA-256 校验后安装在本机独立版本目录，实际命令路径、组件下载地址及哈希记录于 Mac 本机 `~/Library/Developer/TermLink/DEV_ENV_MANIFEST.json`。只设置构建进程的 PATH / RUSTC / CARGO_HOME，没有修改系统 PATH。

## 执行构建

先使用选中的 Cargo 准备锁定依赖缓存：

```sh
PATH="/absolute/path/to/1.97.1/bin:$PATH" \
RUSTC=/absolute/path/to/1.97.1/bin/rustc \
CARGO_HOME=/absolute/path/to/cargo-cache \
/absolute/path/to/1.97.1/bin/cargo fetch --locked
```

随后离线构建；`--output` 必须是不存在的新目录：

```sh
CARGO_HOME=/absolute/path/to/cargo-cache \
python3 -B scripts/build_ios.py \
  --source-root /absolute/path/to/local/clean/terminal-core \
  --cargo /absolute/path/to/1.97.1/bin/cargo \
  --output /absolute/path/to/new-ios-build
```

`--source-root` 默认为脚本所在的 core 仓库。传入单独的干净本地检出目录，可从工作目录中的构建脚本驱动已提交源码，构建记录会分别记录源码 revision / 内容指纹和驱动脚本 SHA-256。默认拒绝脏源码；显式 `--development` 才允许并真实记录 `source_dirty=true`。不覆盖已有输出，也不在构建期间安装工具或下载依赖。

脚本先运行 `cargo test --workspace --all-targets --all-features --locked --offline`，再对三个目标执行 Release 构建并查询 `native-static-libs`。保留仓库的 `panic=unwind`；不会改为 abort。

## 产物与来源记录

```text
new-ios-build/
├── native/terminal-core/ios/TermLinkTerminalCore.xcframework/
│   ├── ios-arm64/TermLinkTerminalCore.framework/
│   └── ios-arm64_x86_64-simulator/TermLinkTerminalCore.framework/
├── terminal-core.lock.json
├── build-info.json
├── logs/
├── staging/
└── target/
```

设备 arm64 与模拟器 arm64 是不同平台，分别放在不同切片；只有模拟器 arm64/x86_64 使用 `lipo` 合并。每个切片是静态 `.framework`，提供 `TermLinkTerminalCore` 模块和 `<TermLinkTerminalCore/termlink_terminal.h>`，无需复制头文件源码到应用绑定目录。

锁文件记录每个 XCFramework 文件的大小、SHA-256、`platform: "ios"`、真实源码 revision、dirty 状态及工具链。构建前后 revision、status、源码内容或驱动脚本变化会阻止完成锁文件写入。锁文件最后写入，失败输出中的日志可用于排查，但没有成功锁的目录不算完成产物。

`build-info.json` 额外记录源码指纹、驱动哈希、三个 target、实际 Xcode/SDK 路径及 rustc 报告的系统链接库。本轮三个 target 均为 `-lSystem -lc -lm`，后续构建仍查询实际输出，不硬编码假定。

## 应用导入边界

本产物的 `terminal-core.lock.json` **只覆盖 iOS**，不同于现有五库 Windows/Android 发布包。应用已有二进制可能固定其他 revision；合并依赖时必须保留各平台真实来源，不能把旧 Windows/Android 二进制伪记为新 iOS revision，也不能直接覆盖应用现有五库锁而丢失其记录。

本轮 core 构建使用 `f51936441dea83fa2f9459386fb6c35b90102979` 的干净本地源码。应用现有 Windows/Android 锁为 `1c907c51b3c6652b23a7d7216ff1bb13d3410a69`。随后经用户要求，应用已通过独立 `terminal-core.ios.lock.json` 导入 iOS 产物，保持原五库和 `terminal-core.lock.json` 字节不变；Xcode 正式链接 XCFramework，全部 Debug/Release 构建强制校验独立 iOS 锁。应用迁移范围见应用仓库 `docs/development/IOS_NATIVE_CORE.md`。

本地构建不会签名发布 core 依赖包或替换正式五库 Release。完整对应源码、许可证及发布步骤仍按 [RELEASE.md](RELEASE.md) 执行。

## 验证

构建脚本的路径、来源、命令计划、哈希和元数据测试：

```sh
python3 -B scripts/test_build_ios.py
```

`scripts/apple_core_smoke.c` 直接引用打包框架头文件并链接打包二进制，验证 C ABI/布局、ANSI/UTF-8、Ctrl+C、legacy Render V4、graphics/Unicode16 Render V5 和快照导入导出。三个切片都执行 C 编译与链接；arm64 模拟器可运行该程序：

```sh
xcrun --sdk iphonesimulator clang \
  -target arm64-apple-ios17.0-simulator \
  -isysroot "$(xcrun --sdk iphonesimulator --show-sdk-path)" \
  -std=c11 -Wall -Wextra -Werror -O2 -fmodules \
  -F /absolute/path/to/TermLinkTerminalCore.xcframework/ios-arm64_x86_64-simulator \
  -framework TermLinkTerminalCore scripts/apple_core_smoke.c \
  -lSystem -lc -lm -o /absolute/path/to/core-smoke
codesign --sign - /absolute/path/to/core-smoke
xcrun simctl spawn <booted-simulator-uuid> /absolute/path/to/core-smoke
```

2026-10-25 已通过固定工具链的格式与 Clippy 检查、837 项 Mac host Rust 测试、14 项构建脚本测试、三个目标的实际 Release 构建与 C 链接、Objective-C/Swift 模块导入，以及 arm64 / iOS 27.0 模拟器中两个 profile 的原生执行。smoke 拒绝带 `NDEBUG` 编译，避免断言与被测调用被优化掉而假报通过。

应用临时副本使用新核心通过 **34 项模拟器测试，0 失败**，包括现有 Objective-C 桥接、中文文本 Render V4 解码、Ctrl+C 及快照恢复。设备 arm64 的无签名应用 Release 消费构建也通过，未安装或发布。有效产物通过应用 iOS 校验器；篡改 digest 的锁被拒绝。实测期间修正了应用校验脚本在 iOS `SDKROOT` 下调用 Mac Swift 的问题：校验必须显式使用 `xcrun --sdk macosx swift`。

随后应用正式导入并增加 legacy 冻结历史/锚点及 Shell 状态桥接，iPhone 与 iPad 模拟器各 **48 项测试通过**，独立 iOS 锁校验器 **16 项防篡改测试通过**，正式工程设备 arm64 无签名 Release 编译通过。应用不再需要通过命令行覆盖 framework 搜索路径；没有把这些结果当作真机或真实 Relay/主机验收。

本轮完整产物与验证报告保存在本机 core 仓库 `dist/ios-f519364-20261025/`，其中 `validation/checks.json` 与 `BUILD_REPORT.md` 记录验证范围；`dist/` 被 Git 忽略，不会随源码提交。编译缓存保留在 Mac 本地临时构建目录。

设备 arm64 已编译/链接，x86_64 模拟器已编译/链接；本轮没有 iPhone 真机执行或 Intel 模拟器执行。核心运行、应用端到端 Relay/主机/控制租约和发布验收分别记录。
