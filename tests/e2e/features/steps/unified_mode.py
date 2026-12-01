"""Step definitions for the unified-mode e2e features (LCORE-2343).

Only the startup-log evidence step lives here. Everything else the four
``unified-mode-*.feature`` files need — applying a configuration, restarting
containers, hitting ``readiness`` and ``query`` — resolves through the generic
steps, and the configuration validation, migration and synthesis assertions
moved to ``tests/integration/`` (``test_unified_mode_cli.py``,
``test_unified_synthesis.py``): e2e steps observe the deployed stack from
outside and never import from or execute anything under ``src/``. See
``docs/testing/e2e_testing.md``, "Choosing the Test Layer".

E2E runs library mode only (OGX in-process with lightspeed-stack).
"""

import re
import subprocess

from behave import then  # pyright: ignore
from behave.runner import Context


def _container_started_at(container: str) -> str:
    """Return the container's last start timestamp (RFC 3339) from ``docker inspect``."""
    result = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.StartedAt}}", container],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (
        result.returncode == 0
    ), f"docker inspect {container} failed: {result.stderr[-500:]}"
    started_at = result.stdout.strip()
    assert started_at, f"docker inspect {container} returned no StartedAt"
    return started_at


@then("the lightspeed-stack container logs contain synthesized run.yaml")
def container_logs_show_synthesis(context: Context) -> None:
    """Assert the lightspeed-stack container logged the synthesized-config path.

    Library mode: the lightspeed-stack container synthesizes in-process and logs
    "Using synthesized OGX config at <path>".

    ``docker logs`` accumulates across ``docker restart``, and the CI baseline
    configurations already synthesize on the very first compose boot — so an
    unscoped read would pass on evidence from an earlier boot. The read is
    therefore limited to lines since the container's current ``StartedAt``, i.e.
    the restart the scenario just performed under the unified fixture.
    """
    container = "lightspeed-stack"
    pattern = r"Using synthesized OGX config at \S+"

    started_at = _container_started_at(container)
    result = subprocess.run(
        ["docker", "logs", "--since", started_at, container],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (
        result.returncode == 0
    ), f"docker logs {container} failed: {result.stderr[-500:]}"
    logs = result.stdout + result.stderr
    assert re.search(pattern, logs), (
        "Expected lightspeed-stack startup log line matching "
        f"{pattern!r} after restart at {started_at}; last 800 chars:\n"
        f"{logs[-800:]}"
    )
