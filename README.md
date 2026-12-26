# stopcrashing

A Claude Code skill that lets Claude run renders, builds, encodes and other heavy jobs without taking your computer down.

I kept having Claude run ffmpeg, Blender, Roblox Studio and app builds at the same time, and my computer kept crashing. Running everything one by one fixes that but wastes hours. This puts the jobs in a queue that knows what each one needs, runs as many together as the machine can hold, and pauses some if memory gets low.

## Install

In Claude Code:

```
/plugin marketplace add SakethSripada/stopcrashing
/plugin install stopcrashing@stopcrashing
```

It needs Python 3.8 or newer and nothing else. It runs on macOS and Linux. Windows is not supported yet.

That is all there is to set up. You keep asking Claude for things as usual.

The plugin includes a hook that catches heavy commands Claude tries to run directly and sends them to the queue. It knows about 150 command-line tools and 40 desktop apps, and adds about 4 ms to other commands. If you only want the skill, copy `skills/stopcrashing` into `~/.claude/skills/`. Claude will then use it when it thinks to, but nothing enforces it.

## What it does

Claude puts `stopcrashing run --` in front of a heavy command. The job starts when there is room for it.

- **It learns what jobs need.** The first run uses a rough guess for the tool. After that it uses the memory and cores it measured in earlier runs.
- **It counts memory that is promised, not just memory in use.** A build that will grow to 4 GB has 4 GB set aside from the start.
- **It overlaps jobs that use different things.** A GPU render, a small encode and a test run can go together. Two GPU renders cannot.
- **It steps in when memory runs low.** The newest job is frozen in place and continues later. If freezing is not enough, one job is stopped, and Claude is told why.
- **It watches disk space, and heat on a Mac.** macOS swaps to your disk, so a full disk can crash a Mac that is low on memory.
- **Every Claude session shares the queue.** Five sessions in five projects still take turns.

## Staying out of your way

- Jobs run at low CPU priority, and on a Mac at low disk priority, so your apps go first.
- Some memory is always kept free for you.
- It never delays, pauses or closes your apps. Opening Blender or Roblox Studio is instant, and the jobs work around it.
- A quick job does not sit behind an hour-long render if there is any room for both.
- Commands that have proved small in a project skip the queue.
- There is no background service. When no jobs are running, nothing is running.
- If its own files are damaged or cannot be written, it recovers or gets out of the way.

If you approve commands by hand, Claude Code will ask about `stopcrashing run -- npm test` even if you already allowed `npm test`, because it is a different command. The skill does not approve itself, since that would let any command through. Choosing "don't ask again" on the ones you use settles it.

## Does it work

This is the same batch of eight jobs, each using 500 MB, in a container with 2 GB of memory, 4 cores and no swap:

| | Finished | Killed for memory | Time |
|---|---|---|---|
| All at once | 4 of 8 | 4 | 7s |
| One at a time | 8 of 8 | 0 | 41s |
| stopcrashing | 8 of 8 | 0 | 27s |
| stopcrashing, told each job needs only 100 MB | 8 of 8 | 0 | 35s |

You can repeat it with `tests/pressure/run.sh`. It needs Docker.

## See what is going on

Ask Claude, or run it yourself. If you copied the skill into place, this alias makes the command available in your terminal:

```bash
alias stopcrashing=~/.claude/skills/stopcrashing/scripts/stopcrashing
```

`stopcrashing watch` gives a live view:

```
TIGHT on memory. Heavy jobs go one at a time
  memory  2.3 GB available of 16.0 GB, 1.6 GB kept free for you
  swap    7.7 GB used
  cpu     5.9 of 8 cores busy
  disk    15.2 GB free

Jobs
  1    encode                     running 7s, 0.6 GB of 2.0 GB expected, 3.0 cores
  2    Blender render             waiting for other jobs, the machine is tight on memory so they go one at a time

Biggest users outside these jobs
    7.9 GB   0.0 cores  Virtual machine (Docker or similar)
    4.5 GB   0.2 cores  Google Chrome
```

`stopcrashing report` shows what was running in the minutes before the last restart, so after a crash you can see what led up to it.

## What it cannot do

No tool can promise your computer will never crash. This one goes after the usual way Claude causes it, which is starting too much at once. It does not cover:

- Apps you run yourself. It leaves room for them and works around them, but cannot stop them from using everything.
- Heavy commands it does not recognize, such as a custom script that calls Blender. The skill tells Claude to queue these too, but the hook only catches tools it knows.
- The first run of something unusually large. Until it has been measured, the estimate is a guess, and the guard has to catch it.
- Work inside Docker on a Mac. It decides when a build starts, but cannot pause it inside Docker's virtual machine.
- GPU memory. It runs one GPU job at a time and does not measure how much each one uses.
- Bad drivers, failing hardware and macOS bugs.

## Settings

Optional, in `~/.stopcrashing/config.json`:

```json
{
  "reserve_gb": 3,
  "cores": 6,
  "gpu_slots": 1,
  "nice": 10
}
```

`reserve_gb` is the memory kept free for you, 10% of the total by default. `cores` is how many cores jobs may use together. `nice` is how readily jobs give way to your apps, from 0 to 19.

Job commands, logs and measurements stay in `~/.stopcrashing` on your computer. Nothing is sent anywhere.

## Contributing

To add a tool, put it in [`workloads.py`](skills/stopcrashing/scripts/stopcrashing_lib/workloads.py) with a line in `tests/test_workloads.py`, and add its name to `heavy-words.txt`. Notes on making a tool lighter go in [`references`](skills/stopcrashing/references). The scheduling rules are all in `plan()` in [`scheduler.py`](skills/stopcrashing/scripts/stopcrashing_lib/scheduler.py).

```bash
python3 -m unittest discover -s tests
```

MIT license.
