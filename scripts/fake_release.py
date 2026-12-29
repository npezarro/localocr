"""Stand-in for GitHub's "latest release" answer, serving freshly built files (update tests in CI).

    python scripts/fake_release.py PORT FOLDER"""
import functools
import hashlib
import http.server
import json
import os
import socketserver
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from localocr import __version__  # noqa: E402


class Server(http.server.ThreadingHTTPServer):
    def server_bind(self):
        """Without HTTPServer's look-up of this computer's own name, which can hang on a Mac."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main(port, folder):
    assets = []
    for name in os.listdir(folder):
        if name.startswith("LocalOCR-") and name.endswith((".zip", ".exe")):
            with open(os.path.join(folder, name), "rb") as f:
                data = f.read()
            assets.append({"name": name, "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                           "browser_download_url": "http://127.0.0.1:%d/%s" % (port, name)})
    with open(os.path.join(folder, "latest.json"), "w") as f:
        json.dump({"tag_name": "v" + __version__, "body": "Test release", "assets": assets}, f)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=folder)
    Server(("127.0.0.1", port), handler).serve_forever()


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
