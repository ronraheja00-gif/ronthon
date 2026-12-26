import cgi_free_site as site
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ["RONTHON_HOME"] = tempfile.mkdtemp(prefix="ronthon-test-")
os.environ["RONTHON_TEST"] = "1"
if Path("/opt/pw-browsers/chromium").exists():
    os.environ.setdefault("RONTHON_CHROME", "/opt/pw-browsers/chromium")
sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture()
def cfg(monkeypatch):
    from ronthon import config, db, llm
    monkeypatch.setattr(llm, "signed_in", lambda fresh=False: True)
    for name in ("ronthon.db", "config.json"):
        config.path(name).unlink(missing_ok=True)
    db.init()
    c = config.load()
    c["profile"].update(full_name="Test Person", email="t@example.com", phone="+10000000000", city="Pune",
                        occupation="Designer", skills="HTML")
    c["secrets"].update(github_token="x", gmail_address="t@example.com", gmail_app_password="x")
    c["settings"].update(authorised=True, show_browser=False, sources=[])
    config.save(c)
    return c


@pytest.fixture()
def server():
    s = site.start()
    yield s
    s.shutdown()
