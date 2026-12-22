"""Product screens have real paths. /builder and /builder/<project> are the same
single-page app as /, so the server answers them with index.html."""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import server                                       # noqa: E402

built = (server._UI / "index.html").exists()


@pytest.mark.skipif(not built, reason="ui/dist is not built")
@pytest.mark.parametrize("path", ["/builder", "/builder/proj_abc", "/platform",
                                  "/platform/sessions", "/platform/sessions/sesn_abc",
                                  "/platform/memory/memstore_abc"])
def test_product_paths_serve_the_app(path):
    with TestClient(server.app) as c:
        r = c.get(path)
    assert r.status_code == 200
    assert '<div id="root">' in r.text
    assert r.headers["cache-control"] == "no-store"
