"""Puts the project on the user's GitHub with a live demo link."""
from __future__ import annotations

import base64
import re
import time
from datetime import date
from pathlib import Path

import httpx

API = "https://api.github.com"

MIT = """MIT License

Copyright (c) {year} {name}

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""


def _call(http: httpx.Client, method: str, path: str, **kw) -> dict:
    r = http.request(method, API + path, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"GitHub {method} {path}: {r.status_code} {r.json().get('message', '')[:200]}")
    return r.json() if r.content else {}


def github(token: str, folder: Path, pack: dict, owner_name: str, transport=None) -> dict:
    slug = re.sub(r"[^a-z0-9]+", "-", pack["name"].lower()).strip("-")[:50] or "project"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    with httpx.Client(headers=headers, timeout=120, transport=transport) as http:
        login = _call(http, "GET", "/user")["login"]
        name = slug
        for n in range(2, 20):  # never write into a repository that already exists
            if http.get(f"{API}/repos/{login}/{name}").status_code == 404:
                break
            name = f"{slug}-{n}"
        else:
            raise RuntimeError("Could not find a free repository name")
        _call(http, "POST", "/user/repos", json={"name": name, "description": pack["tagline"][:300], "auto_init": True})
        repo, live = f"/repos/{login}/{name}", f"https://{login.lower()}.github.io/{name}/"
        readme = (f"# {pack['name']}\n\n{pack['tagline']}\n\n**Live demo:** {live}\n\n{pack['description_md']}\n\n"
                  "## Run it\n\nOpen `index.html` in a browser. Nothing to install.\n")
        files = {"index.html": (folder / "index.html").read_bytes(), "README.md": readme.encode(),
                 "LICENSE": MIT.format(year=date.today().year, name=owner_name).encode(),
                 "deck.pdf": (folder / "deck.pdf").read_bytes(), "demo.mp4": (folder / "demo.mp4").read_bytes()}
        tree = [{"path": p, "mode": "100644", "type": "blob", "sha": _call(
            http, "POST", f"{repo}/git/blobs", json={"content": base64.b64encode(b).decode(), "encoding": "base64"})["sha"]}
            for p, b in files.items()]
        branch = _call(http, "GET", repo)["default_branch"]
        parent = _call(http, "GET", f"{repo}/git/ref/heads/{branch}")["object"]["sha"]
        sha = _call(http, "POST", f"{repo}/git/trees", json={"tree": tree})["sha"]
        commit = _call(http, "POST", f"{repo}/git/commits", json={"message": pack["name"], "tree": sha, "parents": [parent]})["sha"]
        _call(http, "PATCH", f"{repo}/git/refs/heads/{branch}", json={"sha": commit})
        _call(http, "POST", f"{repo}/pages", json={"source": {"branch": branch, "path": "/"}})
    with httpx.Client(timeout=20, follow_redirects=True, transport=transport) as http:
        for _ in range(40):
            if http.get(live).status_code == 200:
                break
            time.sleep(10)
        else:
            raise RuntimeError("The live demo page did not come up on GitHub Pages")
    return {"repo": f"https://github.com/{login}/{name}", "live": live, "video_file": live + "demo.mp4", "deck_pdf": live + "deck.pdf"}
