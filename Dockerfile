# Meridian Shift — one image, three entrypoints.
#
# world    -> python -m shift.world     (control :8000, servers :8001-8004)
# gateway  -> python -m shift.gateway   (:8080)
# operator -> python -m shift.ui        (:8501)
#
# Same build for all three, so they cannot drift apart. Dependencies resolve in
# a stage that is thrown away, and the runtime stage carries no build tools, no
# dev dependencies and no root.

# The interpreter is pinned to 3.12 to match `requires-python`, ruff's
# `target-version` and pyright's `pythonVersion`. "Three services, one image, so
# they cannot drift" is weaker if the image runs a different Python from the one
# the gates type-check and the tests pass under.

# ─ build ────────────────────────────────────────────────────────────────────
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS build

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Lockfile first, so a source edit does not re-resolve the world.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Both packages: the given library and our service layer (plan.md §8).
COPY meridian/ ./meridian/
COPY shift/ ./shift/

# `pyproject.toml` declares `readme = "README.md"`, and hatchling reads it while
# building the project below. Copied here rather than with the lockfile so that
# editing the README does not invalidate the dependency layer.
COPY README.md ./

# `shift/ui/theme.py` parses this file's front matter at import, resolving it
# as `/app/DESIGN.md`. Left out of the image, the UI comes up with no tokens
# inside the container while working perfectly on the author's machine, where
# the file is on disk whether the image carries it or not.
COPY DESIGN.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# ─ runtime ──────────────────────────────────────────────────────────────────
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

# Unprivileged, and owns only what it must write to.
RUN groupadd --gid 10001 shift \
 && useradd --uid 10001 --gid shift --no-create-home --shell /usr/sbin/nologin shift \
 && mkdir -p /app/runs /var/lib/shift/memory /var/lib/shift/audit \
 && chown -R shift:shift /app /var/lib/shift

WORKDIR /app

COPY --from=build --chown=shift:shift /app/.venv /app/.venv
COPY --from=build --chown=shift:shift /app/meridian /app/meridian
COPY --from=build --chown=shift:shift /app/shift /app/shift
COPY --from=build --chown=shift:shift /app/DESIGN.md /app/DESIGN.md

# What this image was built from. A record made in here cannot ask git, and
# a write-up assembled from twelve of them needs each to name its own code.
# Unset it and a record says `unknown`, which is the honest answer rather
# than a sha somebody remembered.
ARG SHIFT_COMMIT=""
ENV SHIFT_COMMIT=$SHIFT_COMMIT

USER shift

# No CMD. Every service is this image with an explicit command, and a default
# would make it ambiguous which one you got.
