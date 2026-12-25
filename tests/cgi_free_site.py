"""A tiny hackathon site: event page, rules, entry form, confirmation."""
import threading
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EVENT = "<h1>Tiny Tools Hack</h1><p>" + "Build a small useful browser tool. Free, online, open to everyone. " * 8 + "</p><a href=/rules>Rules</a> <a href=/enter>Enter now</a>"
RULES = "<h1>Rules</h1><p>AI tools are allowed with disclosure. Submit a prototype, a deck and a video under 2 minutes.</p>"
FORM = """<h1>Your entry</h1><form method=post enctype=multipart/form-data action=/enter>
<label>Full name* <input name=name required></label><label>Email* <input type=email name=email required></label>
<label>Project title* <input name=title maxlength=40 required></label><label>About* <textarea name=about required></textarea></label>
<label>Video link* <input name=video required></label>
<label for=track>Track</label><select id=track name=track><option>Pick one</option><option>Productivity</option></select>
<label>Deck* <input type=file name=deck style="opacity:0" required></label>
<label>Account password <input type=password name=pw></label>
<label><input type=checkbox name=rules required> I accept the rules</label>
<label><input type=checkbox name=news> Send me newsletters</label>
<button>Submit entry</button> <button type=button>Pay for featured listing</button></form>"""


def start():
    class H(BaseHTTPRequestHandler):
        def _send(self, body):
            data = f"<!doctype html><title>Hack</title><body>{body}".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send({"/": EVENT, "/rules": RULES, "/enter": FORM}.get(self.path, "nothing"))

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            msg = BytesParser(policy=default).parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
            self.server.entries.append({p.get_param("name", header="content-disposition"): p.get_payload(decode=True) for p in msg.iter_parts()})
            self._send("<h1>Thank you, your entry has been received.</h1>")

        def log_message(self, *a):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    s.entries = []
    s.url = f"http://127.0.0.1:{s.server_port}"
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s
