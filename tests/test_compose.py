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


def test_memstore_is_private_and_backed_up():
    """Memory lives in its own database on the shared server: it must be reachable
    only through Caddy, and the nightly dump must cover that database too, or the
    backups look complete while missing every agent's memory."""
    services = _services()
    mem = services["memstore"]
    assert "127.0.0.1:" in mem, "memstore's port must be bound to loopback"
    assert "@postgres:5432/memstore" in mem
    # one set of credentials: the platform's keys, not a second admin token
    assert "PLATFORM_API_TOKEN" in mem and "MEMSTORE_ADMIN_TOKEN" not in mem
    assert "pg_dump -h postgres -U platform memstore" in services["backup"]
    caddy = (COMPOSE.parent / "deploy" / "Caddyfile").read_text()
    assert "handle_path /memstore/*" in caddy and "reverse_proxy memstore:8080" in caddy
