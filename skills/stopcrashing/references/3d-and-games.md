# 3D and games

## Blender

- Arguments run in order, so `-t`, `-s` and `-e` go before `-a`: `blender -b scene.blend -t 4 -s 1 -e 100 -a`.
- Render to image frames, not straight to video. A stopped render then loses one frame instead of everything.
- In the scene's output settings, turn off Overwrite and turn on Placeholders so a rerun continues where it stopped.
- For memory: use Simplify to cap texture size and subdivision, and turn off Persistent Data.
- If the GPU runs out of memory, render on the CPU with `-- --cycles-device CPU` at the end. It is slower.
- Split animations into frame ranges, one job each. Give them the same `--name`.

## Roblox Studio

- Memory grows over a long session. Saving, closing and reopening brings it back down. Ask first.
- Use `--lock studio` for anything that drives Studio, so two agents never do it at once.
- When preparing assets, finish the Blender or ffmpeg work before a long playtest, not during it.

## Unity

- Batch mode cannot open a project that the editor already has open. Use a `--lock` per project.
- `-job-worker-count N` limits worker threads.
- The first import of a project is the heaviest part. Give it its own `--name` so it does not skew later estimates.

## Unreal

- Compiling needs roughly 1.5 GB or more for each parallel action. Set `MaxParallelActions` under `BuildConfiguration` in `BuildConfiguration.xml`.
- Compile shaders, cook and package as separate steps where possible, and close the editor first if the user agrees.

## Godot, Houdini, COLMAP and others

- Godot exports are light. Importing a large project for the first time is not.
- Houdini and other simulators: write caches to disk per frame, and render from the cache as a separate job.
- Photogrammetry memory depends on image size and count. Downscale the images first.
