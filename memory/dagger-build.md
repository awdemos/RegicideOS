# Dagger build - working invocation

**Verified working:** 2026-08-26

Rootless Podman is not supported by the Dagger engine (the engine must create
the `dagger0` bridge, which requires root). The pipeline fails fast with an
explicit error from `_check_container_runtime()` in
`build-system/dagger_pipeline.py` when it detects rootless Podman.

What works:

```bash
sudo systemctl enable --now podman.socket
DOCKER_HOST=unix:///run/podman/podman.sock sudo -E \
    ~/.local/bin/dagger run .venv/bin/python build-system/dagger_pipeline.py --plain
```

Notes:

- Use the full path `~/.local/bin/dagger` - `sudo` resets `PATH`, so a bare
  `dagger` is not found when it is only installed for the user.
- Run the pipeline with `.venv/bin/python`, not bare `python` - under `sudo`
  the system interpreter is used, which lacks the `dagger-io` package
  (`ModuleNotFoundError: No module named 'dagger'`). The repo `.venv` has it.
- The `regicide-binpkgs-v5` binpkg cache lives in the Dagger engine's
  `/var/lib/dagger` volume. If the engine container must be recreated, reuse
  its existing volume or the whole Gentoo binpkg cache is lost.
- If the engine container wedges (podman reports it "Up" but crun says it is
  not running, e.g. after suspend/resume), remove and recreate the container
  with the same `/var/lib/dagger` volume; a plain `podman restart` can fail
  with stale netavark/nftables state.

## Detached (hours-long) builds without a terminal

Agent/CI harnesses whose background wrapper cannot allocate a pty will kill
the build client ("open terminal failed: not a terminal"). Detach via a
systemd user unit instead - it survives session teardown and needs no pty:

```bash
cat > /tmp/run-build.sh <<'EOF'
#!/bin/bash
set -u
cd /path/to/RegicideOS || exit 1
export PATH="$PWD/.venv/bin:$HOME/.linuxbrew/bin:$HOME/.local/bin:/usr/bin:/bin"
export DOCKER_HOST=unix:///run/podman/podman.sock
export DAGGER_PROGRESS=plain DAGGER_NO_NAG=1
export REGICIDE_SKIP_ROOTLESS_CHECK=1
unset PYTHONPATH
exec dagger run python build-system/dagger_pipeline.py --plain >> /tmp/build.log 2>&1
EOF
systemd-run --user --unit=regicideos-dagger-build --collect bash /tmp/run-build.sh
systemctl --user status regicideos-dagger-build   # monitor
```

Gotchas that bite here:

- Put the brew `docker` CLI (or any docker-compat client) on PATH **before**
  `/usr/bin`: without it dagger cannot see the rootful engine and spins a
  throwaway rootless engine that fails on the `dagger0` bridge.
- `REGICIDE_SKIP_ROOTLESS_CHECK=1` is required in detached contexts - the
  guard's `docker info` heuristic reports `rootless: true` for the unprivileged
  client even against the rootful socket (see above).
- The user unit dies on logout unless lingering is enabled
  (`loginctl show-user "$USER" | grep Linger`).
- Dagger cache makes killed runs resumable: completed stage execs are cached;
  an in-flight emerge restarts that stage but skips merged packages.

