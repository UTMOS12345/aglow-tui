"""Send photos from the phone straight to the note converter:  aglow convert phone

Shows a QR code. The phone (in the same Wi-Fi) opens a small page: name the notebook, take or choose photos, send, convert,
and watch the progress. Nothing goes through the internet.

Safety: runs only while this command is open (and stops after 20 idle minutes), the address holds a random key that is new
every time, only pictures, PDFs and text files up to 40 MB are taken, they can only land in the drop folder, and nothing on
the laptop can be read through it except the names and the state of the conversions. Use it in a Wi-Fi you trust: it is http.
"""

import json
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import machine

from . import conv_common as cc
from . import conv_write

PORT = 8765
IDLE = 20 * 60
BIG = 40_000_000
MANY = 300
START = {".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".png": b"\x89PNG", ".pdf": b"%PDF", ".webp": b"RIFF", ".heic": None, ".txt": None, ".md": None}

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Aglow converter</title><style>
:root{color-scheme:light dark;--line:#8886}*{box-sizing:border-box}body{font:17px/1.45 system-ui,sans-serif;margin:0 auto;max-width:34rem;padding:1.2rem}
h1{font-size:1.3rem;margin:0 0 1rem}label{display:block;margin:1rem 0 .3rem}input[type=text]{width:100%;font:inherit;padding:.7rem;border:1px solid var(--line);border-radius:.5rem}
button,.pick{display:block;width:100%;font:inherit;font-weight:600;text-align:center;padding:.9rem;margin:.8rem 0;border:1px solid var(--line);border-radius:.5rem;background:none;color:inherit}
button.go{background:#1b6e4b;border-color:#1b6e4b;color:#fff}button:disabled{opacity:.45}input[type=file]{position:absolute;opacity:0;width:1px;height:1px}
input[type=file]:focus-visible+.pick{outline:3px solid #1b6e4b}progress{width:100%;height:.8rem}ul{padding:0;list-style:none}li{padding:.5rem 0;border-top:1px solid var(--line)}small{opacity:.75}
</style></head><body><h1>Send pages to Aglow</h1>
<label for="name">Name of the notebook or topic</label><input id="name" type="text" maxlength="80" placeholder="for example: Optics notes" autocomplete="off">
<input id="files" type="file" multiple accept="image/*,application/pdf,.txt,.md"><label class="pick" for="files">Take or choose photos</label>
<p id="chosen" aria-live="polite">No photos chosen yet. Choose them in the order of the pages.</p>
<button class="go" id="send" disabled>Send</button><progress id="bar" max="1" value="0" hidden></progress><p id="said" role="status"></p>
<button id="convert">Convert everything now</button><h2 style="font-size:1.05rem">State</h2><p id="now">…</p><ul id="jobs"></ul>
<script>
const $=i=>document.getElementById(i),K=location.pathname.replace(/\\/$/,'');let files=[];
function ready(){$('send').disabled=!files.length||!$('name').value.trim()}
$('files').onchange=e=>{files=[...e.target.files];$('chosen').textContent=files.length?files.length+' file(s) chosen':'No photos chosen yet.';ready()};
$('name').oninput=ready;
$('send').onclick=async()=>{const name=$('name').value.trim(),q='?name='+encodeURIComponent(name);$('send').disabled=true;$('bar').hidden=false;let ok=0,bad='';
 for(let i=0;i<files.length;i++){$('said').textContent='Sending '+(i+1)+' of '+files.length;let r=null;
  for(let t=0;t<3&&!(r&&r.ok);t++){try{r=await fetch(K+'/file'+q+'&file='+encodeURIComponent(files[i].name),{method:'POST',body:files[i]})}catch(e){r=null;await new Promise(f=>setTimeout(f,800))}if(r&&r.status<500&&!r.ok)break}
  if(r&&r.ok)ok++;else bad+=' Not sent: '+files[i].name+(r?' ('+await r.text()+').':' (no connection).');$('bar').value=(i+1)/files.length}
 if(ok){const r=await fetch(K+'/done'+q,{method:'POST'});$('said').textContent=ok+' of '+files.length+' sent.'+bad+' '+await r.text()}else $('said').textContent='Nothing was sent.'+bad;
 files=[];$('files').value='';$('chosen').textContent='No photos chosen yet.';ready();look()};
$('convert').onclick=async()=>{const r=await fetch(K+'/convert',{method:'POST'});$('said').textContent=await r.text();look()};
async function look(){try{const s=await(await fetch(K+'/state')).json();$('now').textContent=s.now;$('jobs').replaceChildren(...s.jobs.map(j=>{const l=document.createElement('li'),m=document.createElement('small');l.textContent=j.title+' ';m.textContent=j.state;l.append(document.createElement('br'),m);return l}))}catch(e){$('now').textContent='The laptop does not answer. Is “aglow phone” still open?'}}
look();setInterval(look,4000)
</script></body></html>"""


def safe_name(name):
    """One safe folder or file name: a / becomes a space, so it is never a path, and it is never hidden."""
    name = conv_write.note_title(name).lstrip(". ")
    return name[:80] or "page"


def looks_right(path, ext):
    start = START[ext]
    with open(path, "rb") as f:
        head = f.read(16)
    if ext == ".heic":
        return head[4:8] == b"ftyp"
    return b"\0" not in head if start is None else head.startswith(start)


class Inbox:
    """Files wait in our own folder until all of a notebook are there; then they go to the drop folder together."""

    def __init__(self):
        self.root = cc.STATE / "phone"
        self.lock = threading.Lock()

    def take(self, name, file, stream, size):
        file = Path(str(file).replace("\\", "/")).name
        ext = Path(file).suffix.lower()
        if ext not in START:
            raise cc.Refused("only photos, PDF and text files")
        if not 0 < size <= BIG:
            raise cc.Refused("too large (40 MB at most)" if size else "the file is empty")
        folder = self.root / safe_name(name)
        with self.lock:
            folder.mkdir(parents=True, exist_ok=True)
            n = len(list(folder.iterdir())) + 1
            if n > MANY:
                raise cc.Refused(f"{MANY} files at most")
            part = folder / f"{n:03d}.part"
            part.touch()
        left = size
        with open(part, "wb") as out:
            while left and (block := stream.read(min(left, 1 << 20))):
                out.write(block)
                left -= len(block)
        if left or not looks_right(part, ext):
            part.unlink()
            raise cc.Refused("it did not arrive completely" if left else f"this is not a real {ext[1:]} file")
        part.rename(folder / f"{n:03d} {safe_name(Path(file).stem)[:50]}{ext}")

    def done(self, name):
        """Move the notebook into the drop folder; pages for a name that waits there are added after its pages."""
        folder, to = self.root / safe_name(name), cc.DROP / safe_name(name)
        with self.lock:
            files = sorted(f for f in folder.iterdir() if f.suffix != ".part") if folder.is_dir() else []
            if not files:
                raise cc.Refused("no file has arrived")
            to.mkdir(parents=True, exist_ok=True)
            first = max([int(m[0]) for f in to.iterdir() if (m := re.match(r"\d{3}", f.name))], default=0)
            for i, f in enumerate(files, first + 1):
                shutil.move(str(f), str(to / f"{i:03d}{f.name[3:]}"))
            shutil.rmtree(folder)
        return len(files)

    def left_over(self):
        return [d.name for d in self.root.iterdir() if d.is_dir() and any(f.suffix != ".part" for f in d.iterdir())] if self.root.is_dir() else []


def start_convert():
    """The converter in the background, on its own (it goes on when this page is closed)."""
    from . import convert
    if convert.progress():
        return "It is running already."
    with open(cc.STATE / "phone-convert.log", "wb") as log:
        machine.detached(convert.COMMAND, log)
    return "Started. You can close this page."


def state():
    """What the phone may see: titles and states, no contents."""
    from . import convert
    p, words = convert.progress(), {"queued": "waits", "waiting": "waits for tomorrow's pages", "failed": "failed, tried again at the next run",
                                    "ready": "draft ready, look at it on the laptop", "filed": "in your vault", "running": "being converted"}
    jobs = [{"title": j["title"], "state": f"{words[j['status']]}" + (f" ({len(j['notes'])} notes)" if j["status"] == "ready" else "")}
            for j in reversed(convert.jobs()) if j["status"] in words][:8]
    fresh = [{"title": name, "state": "new, not converted yet"} for name in convert.fresh_entries()]
    return {"now": f"{p['percent']} %: {p['title']}, {p['what']}" if p else "Nothing is running.", "jobs": fresh + jobs}


def server(key, port=PORT, inbox=None, convert_now=start_convert, host="0.0.0.0"):
    inbox = inbox or Inbox()

    class Handler(BaseHTTPRequestHandler):
        timeout = 60

        def log_message(self, *a):
            pass

        def answer(self, code, text, kind="text/plain"):
            body = text.encode()
            self.send_response(code)
            for k, v in (("Content-Type", f"{kind}; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                         ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def route(self):
            url = urlsplit(self.path)
            first, _, rest = url.path.lstrip("/").partition("/")
            if not secrets.compare_digest(first.encode(), key.encode()):
                time.sleep(0.3)
                self.answer(404, "not found")
                return None, {}
            self.server.last = time.time()
            return rest, {k: v[0] for k, v in parse_qs(url.query).items()}

        def do_GET(self):
            what, _ = self.route()
            if what == "":
                self.answer(200, PAGE, "text/html")
            elif what == "state":
                self.answer(200, json.dumps(state()), "application/json")
            elif what is not None:
                self.answer(404, "not found")

        def do_POST(self):
            what, q = self.route()
            if what is None:
                return
            try:
                if what == "file":
                    size = int(self.headers.get("Content-Length") or 0)
                    if size > BIG:
                        self.close_connection = True
                    inbox.take(q.get("name", ""), q.get("file", ""), self.rfile, size)
                    self.answer(200, "ok")
                elif what == "done":
                    n = inbox.done(q.get("name", ""))
                    print(f"  {datetime.now():%H:%M} {n} file(s) for “{safe_name(q.get('name', ''))}”")
                    self.answer(200, "They are converted tonight, or press “Convert everything now”.")
                elif what == "convert":
                    self.answer(200, convert_now())
                else:
                    self.answer(404, "not found")
            except (cc.Refused, ValueError) as e:
                self.close_connection = True        # the rest of a refused file is not read
                self.answer(400, str(e))
            except OSError as e:
                self.close_connection = True
                self.answer(500, f"the laptop could not store it: {e.strerror}")

    class Server(ThreadingHTTPServer):
        allow_reuse_address = not machine.WINDOWS       # there it would let a second program take the same port

    s = Server((host, port), Handler)
    s.daemon_threads, s.last = True, time.time()
    return s


def address():
    """The laptop's address in the Wi-Fi (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return None


def qr_code(url):
    """In the terminal, with the program qrencode or the Python package segno (Windows). Without them there is only the address."""
    if machine.installed("qrencode"):
        subprocess.run(["qrencode", "-t", "ANSIUTF8", "-m", "2", url])
        return
    try:
        import segno
    except ImportError:
        return
    segno.make(url, error="l").terminal(border=2, compact=True)


def main(argv=None):
    sys.stdout.reconfigure(line_buffering=True)     # the QR code is printed by another program: keep the order
    ip = address()
    if not ip:
        print("no Wi-Fi: connect the laptop and the phone to the same network")
        return 1
    key = secrets.token_urlsafe(9)
    try:
        s = server(key, host=ip)                    # only this network, not every interface
    except OSError as e:
        print(f"port {PORT} is taken: is “aglow convert phone” open in another window? ({e.strerror})")
        return 1
    url, net = f"http://{ip}:{PORT}/{key}", ip.rsplit(".", 1)[0] + ".0/24"
    qr_code(url)
    print(f"Scan this with the phone (same Wi-Fi), or open {url}\nctrl+c stops it. It also stops after {IDLE // 60} minutes without use.")
    if machine.WINDOWS:
        print("If the phone cannot open it, the firewall of Windows blocks it. When it asks about Python, allow private networks (only at home, not in a café).")
    elif machine.installed("systemctl") and subprocess.run(["systemctl", "is-active", "-q", "ufw"]).returncode == 0:
        print(f"If the phone cannot open it, the firewall blocks it. Allow your own Wi-Fi once:\n  sudo ufw allow from {net} to any port {PORT} proto tcp")
    print()

    def watch():
        while time.time() - s.last < IDLE:
            time.sleep(5)
        s.shutdown()
    threading.Thread(target=watch, daemon=True).start()
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        pass
    s.server_close()
    box = Inbox()
    for name in box.left_over():                    # sent, but "done" never came (the phone lost the Wi-Fi)
        print(f"  {box.done(name)} file(s) of “{name}” were not finished by the phone; they are in the drop folder now")
    print("stopped")
    return 0
