#!/bin/sh
# Runs compare.py in a 2 GB, 4-core container with no swap.
# Name parts to run only those: run.sh all serial managed wrong
cd "$(dirname "$0")/../.." || exit 1
exec docker run --rm --memory 2g --memory-swap 2g --cpus 4 -v "$PWD":/repo:ro \
  python:3.12-slim-bookworm python /repo/tests/pressure/compare.py "$@"
