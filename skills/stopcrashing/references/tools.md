# Making jobs smaller or faster

Look at `stopcrashing history` first. It shows the peak memory and average cores each job really used.

## ffmpeg

- A software encode (`libx264`, `libx265`) already uses every core. Two at once take as long as one after the other and need twice the memory.
- `-threads N` before the output file lowers both cores and memory.
- `h264_videotoolbox` and `hevc_videotoolbox` on a Mac, or `h264_nvenc` on NVIDIA, leave the CPU nearly free. Files are larger at the same quality, so use them for previews or when the user agrees.
- Long filter graphs that hold frames (`reverse`, `tile`, large `loop`) can use many gigabytes. Work on short segments and join them.
- Pass `-y`, or a retry fails on the existing file.

## Blender

- Arguments run in order, so `-t`, `-s` and `-e` go before `-a`: `blender -b scene.blend -t 4 -s 1 -e 100 -a`.
- Render to image frames, not straight to video. A stopped render then loses one frame instead of everything.
- In the scene's output settings, turn off Overwrite and turn on Placeholders so a rerun continues where it stopped.
- For memory: use Simplify to cap texture size and subdivision, and turn off Persistent Data.
- If the GPU runs out of memory, render on the CPU with `-- --cycles-device CPU` at the end. It is slower.

## Xcode

- `-jobs N` limits compile jobs. `-maximum-parallel-testing-workers N` limits simulator clones in tests, which are usually what fills memory.
- Two builds sharing one DerivedData folder fail with "database is locked". Use the same `--lock`, or give each its own `-derivedDataPath`.

## Gradle and Android

- `--max-workers=N`, and `org.gradle.jvmargs=-Xmx2g` in `gradle.properties`.
- The Gradle daemon stays in memory after a build. `./gradlew --stop` ends all daemons of that version, including ones the user's IDE started, so ask before using it. `--no-daemon` avoids leaving one.
- Close an emulator you started when you finish with it.

## Cargo, Make, CMake, Go

- `stopcrashing run --cores N` is enough for all of these.
- `make -j` with no number has no limit. Always give one.
- Memory usually peaks when linking. In Rust, `debug = "line-tables-only"` in the dev profile reduces it.
- Cargo builds sharing a target folder block each other, so use the same `--lock`.

## Node and web

- Test runners start one process per core. Use `jest --maxWorkers=N`, `vitest --maxWorkers=N` or `playwright test --workers=N`.
- `NODE_OPTIONS=--max-old-space-size=4096` raises the limit for a build that fails with "heap out of memory". Give the job a matching `--mem`.

## Docker

- On macOS, containers run inside a virtual machine. Its memory is set in Docker Desktop under Settings, Resources, and it rarely shrinks until Docker is restarted.
- stopcrashing decides when `docker build` starts, but pausing the command does not pause the build inside the virtual machine.

## Roblox Studio, Unity, Unreal

- Memory grows over a long session. Saving, closing and reopening brings it back down. Ask first.
- One editor at a time per project. Use a `--lock` for anything that drives it.
- Do renders and exports with the editor closed when the user does not need it open.

## Local models and training

- The weights have to fit in memory with room for context. Use a smaller quantization or context before trying to share the GPU.
- `ollama stop MODEL` unloads a model you loaded.
