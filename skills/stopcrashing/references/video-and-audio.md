# Video and audio

## ffmpeg

- A software encode (`libx264`, `libx265`, `libsvtav1`) already uses every core. Two at once take as long as one after the other and need twice the memory.
- `-threads N` before the output file lowers cores and memory. `-filter_threads N` does the same for filters.
- Hardware encoders leave the CPU nearly free: `h264_videotoolbox` and `hevc_videotoolbox` on a Mac, `h264_nvenc` on NVIDIA, `h264_vaapi` or `h264_qsv` on Linux with Intel graphics. Files are larger at the same quality, so use them for previews or when the user agrees.
- If only the container or the cut changes, use `-c copy`. It takes seconds.
- Memory grows with resolution. Filters that hold frames (`reverse`, `tile`, a large `loop`) can use many gigabytes. Work on short segments and join them.
- Several outputs from one input can be one command, which decodes the input once.
- Pass `-y`, or a retry fails on the existing file.

## AV1

- SVT-AV1 uses a lot of memory at 4K. `--lp N` sets how parallel it is, from 1 to 6, and is not a thread count. In ffmpeg: `-svtav1-params lp=N`.
- `av1an` starts several encoders. `--workers N` limits them, and each one can use over 1 GB at 1080p.

## Remotion

- `--concurrency=N` sets how many browser tabs render at once. Each tab costs memory, so lower this first.

## After Effects, Premiere, Resolve, Final Cut

- Render with `aerender` while the After Effects window is closed, if the user does not need it. Both open means the project is in memory twice.
- Never start an export inside an editor the user is working in without asking.

## Whisper, Demucs and similar

- Smaller models use far less memory. Try `turbo` or `small` before `large`.
- `--threads N` for openai-whisper on CPU, `-t N` for whisper.cpp.
- Long recordings: split at silences and run the parts as separate jobs. A failed part is then cheap to redo.
