"""A small local stand-in for the VNDB API, so tests and demos need no network."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def vn(vid, title, alttitle, released, developer, length, olang="ja"):
    return {"id": vid, "title": title, "alttitle": alttitle, "titles": [{"title": alttitle or title}],
            "aliases": [], "released": released, "developers": [{"id": "p1", "name": developer}],
            "olang": olang, "length": length}


def release(rid, vid, title, released, developer, lang="ja", rtype="complete", official=True, patch=False):
    return {"id": rid, "title": title, "released": released, "official": official, "patch": patch,
            "languages": [{"lang": lang}], "vns": [{"id": vid, "rtype": rtype}],
            "producers": [{"id": "p1", "name": developer, "developer": True}]}


VNS = [
    vn("v4", "Clannad", "CLANNAD", "2004-04-28", "Key", 5),
    vn("v12", "Tomoyo After ~It's a Wonderful Life~", "智代アフター", "2005-11-25", "Key", 3),
    vn("v11", "Fate/stay night", None, "2004-01-30", "TYPE-MOON", 5),
    vn("v50", "Fate/hollow ataraxia", None, "2005-10-28", "TYPE-MOON", 4),
    vn("v97", "Saya no Uta", "沙耶の唄", "2003-12-26", "Nitroplus", 2),
    vn("v33", "Kanon", None, "1999-06-04", "Key", 4),
]
RELEASES = [
    release("r1", "v4", "Clannad Trial", "2004-01-01", "Key", rtype="trial"),
    release("r2", "v4", "Clannad", "2004-04-28", "Key"),
    release("r3", "v4", "Clannad Full Voice", "2008-02-29", "Key"),
    release("r4", "v4", "Clannad English Patch", "2003-01-01", "Fans", lang="en", official=False, patch=True),
    release("r5", "v11", "Fate/stay night", "2004-01-30", "TYPE-MOON"),
    release("r6", "v11", "Fate/stay night [Réalta Nua]", "2012-01-12", "TYPE-MOON"),
    release("r7", "v97", "Saya no Uta", "2003-12-26", "Nitroplus"),
    release("r8", "v33", "Kanon", "1999-06-04", "Key"),
]


class FakeVndb:
    """Use as a context manager; ``url`` replaces ``vndb.API_URL``."""

    def __init__(self):
        self.failures = []       # HTTP status codes to answer with before working normally
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, body))
                status, results = 200, outer.answer(self.path, body)
                if outer.failures:
                    status, results = outer.failures.pop(0), []
                data = json.dumps({"results": results, "more": False}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @staticmethod
    def answer(path, body):
        field, _, value = body["filters"]
        if path == "/release":
            return [r for r in RELEASES if r["vns"][0]["id"] == value[2]]
        if field == "id":
            return [v for v in VNS if v["id"] == value]
        plain = lambda text: re.sub(r"\W", "", text or "").lower()
        return [v for v in VNS if plain(value) in plain(v["title"]) or plain(value) in plain(v["alttitle"])]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
