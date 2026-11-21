# The UI is built here rather than committed. `ui/dist` is a build artifact and
# belongs in .gitignore, but a container that skipped this step would serve the
# API's "not built" page -- honest, and not a showcase.
FROM node:22-slim AS ui
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci
COPY ui/ ./
RUN npm run build


# One image, two entrypoints. The API and the Temporal worker run the same code
# and differ only in which process starts -- a second image would be a second
# thing to keep in step for no benefit.
FROM python:3.12-slim

# curl for the healthcheck, and nothing else: the agent's shell runs in a
# sandbox (PLATFORM_SANDBOX=e2b), not in this container, so this image has no
# business carrying a toolchain for it.
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# requirements first, so a code change does not reinstall the world
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
COPY --from=ui /ui/dist ./ui/dist

# The public documentation, rendered once at build. It is read from the same
# checkout as the code, so it cannot drift from the image it ships in.
RUN python deploy/build_docs.py

# Not root. The sandbox means a tool call does not execute here, but an
# unauthenticated bug should not get root either.
RUN useradd --create-home --uid 10001 platform && chown -R platform:platform /app
USER platform

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080

# uvicorn binds 0.0.0.0 here, unlike serve.py's 127.0.0.1: in a container the
# loopback interface is the container's own and nothing could reach it.
CMD ["python", "-m", "uvicorn", "api.server:app", "--host", "0.0.0.0", "--port", "8080"]
