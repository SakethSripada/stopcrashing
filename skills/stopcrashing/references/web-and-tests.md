# Web builds and test suites

## Test runners

They start one process per core by default, or half the cores, and each has its own copy of the app or a browser. Memory runs out before CPU does.

| Tool | Limit |
|---|---|
| Jest | `--maxWorkers=N`. `--runInBand` for one process. `workerIdleMemoryLimit` in the config restarts workers that leak |
| Vitest | `--maxWorkers=N` |
| Playwright | `--workers=N` |
| pytest-xdist | `-n N`, and `--dist loadfile` if tests in a file share setup |
| Cypress | one at a time on one machine |

While fixing something, run only the affected tests. Run the full suite once at the end.

## Builds

- "JavaScript heap out of memory" is Node's own limit, not the machine's. `NODE_OPTIONS=--max-old-space-size=4096` raises it. Give the job a matching `--mem`.
- Next.js: a production build and a dev server in the same folder both write to `.next`. Stop your dev server first or use a separate checkout.
- Turborepo runs 10 tasks at once by default, and Nx runs 3. Lower them with `--concurrency=N` and `--parallel=N`.
- Source maps for production are often the largest part of a build's memory.
- For TypeScript, `tsc --noEmit --incremental` makes repeat checks much lighter.

## Dev servers and browsers

- Leave dev servers out of the queue, since they never finish. Start one, reuse it, and stop it when you are done.
- Close browsers and pages in your own scripts even when a test fails. Leftover headless browsers are a common slow leak. Only end ones you started.
