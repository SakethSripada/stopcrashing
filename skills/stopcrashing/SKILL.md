---
name: stopcrashing
description: Runs heavy work on the user's computer through a shared queue that watches memory, swap, disk, CPU, GPU and heat, so jobs overlap when there is room and wait or pause when there is not. Use before starting anything heavy (ffmpeg or other video encodes, Blender renders, Xcode, Gradle, Cargo, Docker or web builds, large test suites, Unity or Unreal, local AI models), before opening Roblox Studio, Blender, Xcode or a simulator, when several jobs or agents are working at once, and when the user says their computer is slow, freezing, hot, out of memory or crashing.
license: MIT
compatibility: macOS or Linux with Python 3.8 or newer
---

# stopcrashing

The command is `"${CLAUDE_SKILL_DIR}/scripts/stopcrashing"`, written `stopcrashing` below. Use the full quoted path when you run it.

Every Claude session on the computer shares one queue. The scheduler decides when a job starts, so your part is to hand it jobs, tell it what it cannot see, and act on what it reports.

## Rules

1. Every heavy command goes through `stopcrashing run` or `submit`. That includes your own scripts that render, encode, train or compile. When unsure, use it. The cost is under a second.
2. Hand over jobs as soon as they are ready, each as its own job. Do not hold them back or put them in one long script. The queue can only overlap work it can see.
3. Never quit, kill or pause something you did not start. If the user's own apps are what is using the memory, name them with their sizes and ask.
4. Do not get around the queue when it makes you wait. Find out why with `status`.
5. Keep it out of the user's way. Do not announce the queue, ask permission to use it, or report normal waiting. Speak up only when they have to decide something, when a job was stopped, or when they ask. While a job waits or runs, get on with other work.

## Running jobs

Use `run` with the Bash tool's `run_in_background`. You will be told when it finishes, and the exit code is the command's own.

```bash
stopcrashing run -- ffmpeg -i in.mov -c:v libx264 -y out.mp4
```

Do not run it in the foreground unless you know it is short. Time in the queue counts toward the Bash timeout.

Use `submit` when work must go on after this session ends, or to chain steps. It prints a job number and returns.

```bash
render=$(stopcrashing submit --name intro-render --retry 1 -- blender -b intro.blend -o //frames/#### -a)
stopcrashing submit --after "$render" -- ffmpeg -framerate 30 -i frames/%04d.png -y intro.mp4
```

Shell syntax needs a shell: `stopcrashing run -- bash -c 'a && b | c'`.

| Option | When |
|---|---|
| `--name X` | Give jobs of a similar size one name and different sizes different names (`encode-4k`, `encode-thumb`). Usage is remembered by name and folder, and the next estimate comes from it. |
| `--mem GB` | Only when you have a reason to expect more than usual. Otherwise leave it out and let it measure. |
| `--cores N` | To limit a job so others fit beside it. Cargo, Make, CMake, Go and OpenMP follow it. Others need their own flag too, such as `ffmpeg -threads N` or `blender -t N`. |
| `--gpu`, `--no-gpu` | When a script uses the GPU and its name does not show it, or the reverse. |
| `--lock NAME` | Jobs that must not overlap: same Studio place, simulator, port or build folder. |
| `--after JOB` | It needs another job's result. It is skipped if that job fails. |
| `--retry 1` | The command can safely run twice, such as a render, build or test. Never for uploads, deploys or migrations. |
| `--priority high` or `low` | The user is waiting for it, or it can wait. |

## Desktop apps

Opening an app is never delayed. When you open a large one (Blender, Roblox Studio, Xcode, Premiere and so on), hold room for it so jobs work around it. The plugin's hook does this for `open -a` by itself. If you open the app another way, run:

```bash
stopcrashing hold "Roblox Studio"
```

The hold ends about two minutes after the app closes. Add `--mem GB` if you expect a very large project. Add `--gpu` only for a short stretch of GPU-heavy work in the app, because it keeps every GPU job waiting.

## Reading the machine

`stopcrashing status` shows the state, each job with the reason it is waiting, and the biggest users outside the queue. Look at it before a large batch, when something waits longer than you expect, and when the user asks what is going on.

- **OK**: jobs overlap as far as memory, cores and GPU allow.
- **TIGHT**: mostly one heavy job at a time. Submit as normal.
- **TIGHT on disk**: nothing new starts. Tell the user how much is free. Offer to clear things you made, and list them first.
- **CRITICAL**: jobs are being paused and will continue on their own. Do not start other work.

Waiting on CPU or another job is normal. If a job has waited more than 10 minutes for memory that other apps hold, tell the user which apps and how much, once.

Exit code 75 means a job was stopped to protect the machine. Running the same thing again will usually end the same way. Make it smaller first, using the notes below. Code 76 means the job it depended on failed, so fix that one.

Other commands: `wait JOB...`, `logs JOB`, `cancel JOB...`, `pause JOB...`, `resume JOB...`, `priority JOB high`, `history`, `watch`. Each has `--help`.

## Getting more done

- Pair jobs that use different things. A GPU render, a hardware video encode and a small test run overlap well. Two software encodes do not, since each already uses every core.
- Put work the user is waiting for first, then short jobs, then long ones.
- Split long renders into frame ranges or chunks. They fill gaps, and a stopped one loses little.
- For a batch of similar jobs, submit them all. The first is measured and the rest are packed by that number.
- Stop dev servers, simulators and containers you started once you are finished with them.

## Notes for each kind of tool

Read the one you need when a job is too big, when it was stopped, or when you want two jobs to fit together. They list the settings that change memory and core use.

- [Video and audio](references/video-and-audio.md): ffmpeg, AV1, Remotion, After Effects, Whisper
- [3D and games](references/3d-and-games.md): Blender, Roblox Studio, Unity, Unreal, Houdini
- [Native and mobile builds](references/native-and-mobile-builds.md): Xcode, Gradle, Cargo, C++, Bazel, Flutter, .NET, simulators
- [Web and tests](references/web-and-tests.md): Next.js, Turborepo, Jest, Vitest, Playwright, pytest
- [Containers, models and data](references/containers-models-and-data.md): Docker, Ollama, training, notebooks
- [Anything else](references/anything-else.md): how to size up a tool or script not listed

## After a crash

Run `stopcrashing report`. It lists the readings and jobs from the minutes before the last restart, and any crash reports macOS wrote. Say what the evidence shows. If nothing was recorded, say so and do not guess.
