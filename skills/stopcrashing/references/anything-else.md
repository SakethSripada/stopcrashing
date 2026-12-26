# A tool that is not listed

This works for any command, including the user's own scripts.

1. Run it once at a small size: a few frames, one file, one module. Use `stopcrashing run --name NAME-sample -- ...`.
2. Look at `stopcrashing history` for its peak memory and cores.
3. Work out whether memory grows with the size of the input. If it does, scale up the number and pass it as `--mem` on the first full run. After that, leave `--mem` out.
4. If the script uses the GPU, pass `--gpu`.

Making it smaller:

- Look in `--help` for: threads, jobs, workers, parallel, concurrency, batch, tile, chunk, cache.
- If memory grows with cores, halve the workers. If it grows with input, split the input.
- Many tools follow `OMP_NUM_THREADS`, which `--cores N` sets.

Split work so that each piece writes its own output. A stopped job then costs one piece.
