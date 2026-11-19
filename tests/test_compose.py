"""The deployment file, checked as text: no Docker needed to catch a regression."""
import pathlib
import re

COMPOSE = pathlib.Path(__file__).resolve().parent.parent / "docker-compose.yml"


def _services() -> dict[str, str]:
    """Each top-level service's block, split on its two-space-indented name."""
    text = COMPOSE.read_text().split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    parts = re.split(r"^  ([a-z_-]+):\n", text, flags=re.M)
    return {name: body for name, body in zip(parts[1::2], parts[2::2])}


def test_every_service_comes_back_after_a_reboot():
    """Postgres and Temporal had no restart policy, so a reboot restored the API,
    worker and Caddy and left them crash-looping against a database that was
    still down. A reboot is routine -- the provider does them -- so a service
    without a policy is a deployment that does not survive one."""
    services = _services()
    assert {"postgres", "temporal", "api", "worker"} <= set(services)
    missing = [n for n, body in services.items() if "restart:" not in body]
    assert not missing, f"no restart policy: {missing}"
