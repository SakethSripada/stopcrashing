# Containers, local models and data

## Docker, Podman, Colima, OrbStack

- On macOS, containers run inside a virtual machine. Docker Desktop's limit is under Settings, Resources, and the memory rarely shrinks until Docker is restarted. Changing it restarts the user's containers, so ask.
- Colima: `colima stop`, then `colima start --cpu N --memory N`.
- stopcrashing decides when an image build starts, but on a Mac, pausing the command does not pause the build inside the virtual machine.
- Limit a container with `docker run --memory 2g --cpus 2`.
- Images and build cache fill disks. `docker system df` shows how much. Do not prune without asking.
- An `amd64` image on an Apple silicon Mac is emulated, which is slower and uses more memory. Prefer `arm64`.

## Local models

- The weights have to fit in memory with room for context. A smaller quantization or context length helps most.
- Ollama keeps a model loaded for a few minutes after use. `ollama ps` shows what is loaded, and `ollama stop MODEL` unloads one you loaded. `OLLAMA_MAX_LOADED_MODELS` and `OLLAMA_NUM_PARALLEL` limit the server.
- On a Mac the GPU uses the same memory as everything else, so a 6 GB model takes 6 GB from the other jobs.

## Training

- Lower the batch size and use gradient accumulation to keep the effective size.
- Save checkpoints often and make the script resume from them. Then `--retry 1` is safe.
- Data loader workers each take memory. Start with 2.

## Data work

- Read large files in chunks, or query them with DuckDB or Polars in lazy mode instead of loading them into pandas.
- Notebooks keep every variable until the kernel stops. For long steps, use a script.
- Spark: set `--driver-memory`. Snakemake: `--cores N`. Nextflow: set `executor.cpus` and `executor.memory` in the config.
- Dask, joblib and multiprocessing start one process per core by default. Set the count, since each may copy the data.
