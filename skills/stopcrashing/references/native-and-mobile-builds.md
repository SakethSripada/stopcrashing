# Native and mobile builds

In general: memory peaks at linking, and each parallel compile adds to it. For C++, plan on 1 to 2 GB per compile. If a build is killed for memory, halve the job count before anything else.

`stopcrashing run --cores N` is enough to limit Cargo, Make, CMake and Go. Others need the flag shown.

## Cargo

- `debug = "line-tables-only"` in the dev profile cuts linking memory.
- Builds sharing a target folder block each other, so use the same `--lock`.
- `cargo check` is much lighter than `cargo build` when you only need errors.

## Make, CMake, Ninja, Meson, Bazel

- `make -j` with no number has no limit. Always give one.
- Ninja and Meson: `-j N`.
- Bazel: `--jobs=N` and `--local_resources=memory=MB`. Its server stays in memory; `bazel shutdown` ends the one for that workspace.

## Xcode

- `-jobs N` limits compile jobs. `-maximum-parallel-testing-workers N` limits simulator clones in tests, which are usually what fills memory.
- Two builds sharing one DerivedData folder fail with "database is locked". Use the same `--lock`, or give each its own `-derivedDataPath`.
- Build only what you need: one scheme, one destination, `-configuration Debug`.
- Swift packages: `swift build --jobs N`.

## Simulators and emulators

- One is usually enough. Shut down any you started: `xcrun simctl shutdown <id>` or `adb -s <id> emu kill`.

## Gradle, Kotlin, Android, Maven

- `--max-workers=N`, with `org.gradle.jvmargs=-Xmx2g` and `kotlin.daemon.jvmargs=-Xmx1500m` in `gradle.properties`.
- Both daemons stay in memory after a build. `./gradlew --stop` ends every daemon of that version, including ones the user's IDE started, so ask before using it. `--no-daemon` avoids leaving one.
- Maven: `-T N` sets threads.

## Flutter, React Native, Expo

- These run Xcode or Gradle underneath, so the limits above apply.
- `eas build` runs on Expo's servers and needs no queue. `eas build --local` does.

## .NET, Haskell, Nix

- `dotnet build -m:N`. `dotnet build-server shutdown` ends the compiler servers it leaves behind.
- Stack and Cabal: `-jN`. GHC is memory hungry, so start low.
- Nix: `--max-jobs N --cores N`. The total is the two multiplied.
