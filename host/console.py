"""Crash Encore console: a large-font terminal page that runs host/encore.py commands against the QNX target and
streams their output as it comes. The tiles on the right repeat numbers parsed from that output. The video was filmed
with it. Usage: python host/console.py [port], then open http://127.0.0.1:4230/ and type a command, for example
python host/encore.py crash film --seed 1. Only encore.py subcommands and one grep are accepted."""
import http.server
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWED = [re.compile(r"^python host/encore\.py (crash|replay|shrink|writetest|test|show) [\w-]+( --seed \d+| --driver busdrv-fixed)?$"),
           re.compile(r"^grep -n encore_ sample/busdrv\.c$")]

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>Crash Encore</title><style>
html,body{margin:0;height:100%;background:#0E0B12;color:#C4BABE;font-family:"Cascadia Mono",Consolas,monospace;overflow:hidden}
#hdr{position:absolute;right:56px;top:44px;font:22px "Segoe UI",sans-serif;color:#6E6268;letter-spacing:1px}
#term{position:absolute;left:56px;top:132px;width:1150px;height:704px;font-size:26px;line-height:37px;overflow:hidden;display:flex;flex-direction:column;justify-content:flex-end}
.l{white-space:pre-wrap;word-break:break-word}
.cmd{color:#FFFAF4;margin-top:10px}.cmd b,#prompt b{color:#EC4868}
.bad{color:#FF8A9A}.good{color:#76E2A8}.head{color:#9DB7FF}
#prompt{display:flex;margin-top:10px}#prompt b{margin-right:16px}
#in{flex:1;background:transparent;border:0;outline:0;color:#FFFAF4;font:inherit;caret-color:#FFFAF4;padding:0}
#busy{display:none;color:#FFFAF4;animation:bl 1s steps(1) infinite}@keyframes bl{50%{opacity:0}}
#side{position:absolute;left:1250px;top:132px;width:614px;font-family:"Segoe UI",sans-serif}
.tile{background:#1C1520;border-radius:18px;padding:12px 26px 14px;margin-bottom:14px}
.k{font-size:21px;letter-spacing:2px;text-transform:uppercase;color:#9C9095}
.v{font-size:42px;font-weight:700;color:#FFFAF4;line-height:54px}.v.dim{color:#4A3F48}
.v .bad,.v.bad{color:#FF8A9A}.v .good,.v.good{color:#76E2A8}.v small{font-size:34px}
</style></head><body>
<div id="hdr">QNX 8.0 target &middot; sample driver busdrv</div>
<div id="term"><div id="out"></div><div id="busy" class="l">&#9612;</div><div id="prompt"><b>$</b><input id="in" autocomplete="off" spellcheck="false"></div></div>
<div id="side">
<div class="tile"><div class="k">Messages kept</div><div class="v dim" id="t1">&mdash;</div></div>
<div class="tile"><div class="k">Crash line</div><div class="v dim" id="t2">&mdash;</div></div>
<div class="tile"><div class="k">Crash came back</div><div class="v dim" id="t3">&mdash;</div></div>
<div class="tile"><div class="k">Messages left</div><div class="v dim" id="t4">&mdash;</div></div>
<div class="tile"><div class="k">New test</div><div class="v dim" id="t5">&mdash;</div></div>
</div>
<script>
const out = document.getElementById('out'), inp = document.getElementById('in'), P = document.getElementById('prompt'),
      busy = document.getElementById('busy'), B = document.body;
B.dataset.state = 'idle'; B.dataset.done = '0';
const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;');
let kept = '', t5 = ['', ''];
function tile(id, html, cls) { const e = document.getElementById(id); e.innerHTML = html; e.className = 'v ' + (cls || ''); }
function add(html, cls) {
  const d = document.createElement('div'); d.className = 'l ' + (cls || ''); d.innerHTML = html; out.appendChild(d);
  while (out.children.length > 60) out.removeChild(out.firstChild);
}
function line(t) {
  if (t.startsWith('\u0000exit')) return;
  let c = '';
  if (t.startsWith('== ')) c = 'head';
  else if (/same line: yes|passes|after shrinking|still comes back|survived|^\d+:.*encore_/.test(t)) c = 'good';
  else if (/FAILS|died|went away|crash line|signal 11/.test(t)) c = 'bad';
  add(esc(t), c);
  let m;
  if ((m = t.match(/saved (\d+) messages/))) { kept = m[1]; tile('t1', kept); }
  if ((m = t.match(/crash line, from the core file: .* at (\S+)/))) tile('t2', esc(m[1]), 'bad');
  if ((m = t.match(/same line: yes, on replay (\d+)/))) tile('t3', m[1] === '1' ? 'yes, first try' : 'yes, replay ' + m[1], 'good');
  if (t.startsWith('== shrink') && kept) tile('t4', kept);
  if ((m = t.match(/^\s+(\d+) messages left/))) tile('t4', kept + ' &rarr; ' + m[1]);
  if ((m = t.match(/(\d+) messages before shrinking, (\d+) after/))) tile('t4', m[1] + ' &rarr; ' + m[2], 'good');
  if (/^on busdrv: .*FAILS/.test(t)) t5[0] = '<small>busdrv: <span class="bad">FAILS</span></small>';
  if (/^on busdrv-fixed: .*passes/.test(t)) t5[1] = '<small>busdrv-fixed: <span class="good">passes</span></small>';
  if (t5[0] || t5[1]) tile('t5', t5.filter(Boolean).join('<br>'));
}
async function run(cmd) {
  add('<b>$</b> ' + esc(cmd), 'cmd');
  B.dataset.state = 'busy'; P.style.display = 'none'; busy.style.display = 'block';
  const r = await fetch('/run', {method: 'POST', body: cmd});
  const rd = r.body.getReader(), dec = new TextDecoder(); let buf = '';
  for (;;) {
    const {done, value} = await rd.read(); if (done) break;
    buf += dec.decode(value, {stream: true}); let i;
    while ((i = buf.indexOf('\n')) >= 0) { line(buf.slice(0, i).replace(/\r$/, '')); buf = buf.slice(i + 1); }
  }
  if (buf) line(buf);
  busy.style.display = 'none'; P.style.display = 'flex'; inp.focus();
  B.dataset.done = String(+B.dataset.done + 1); B.dataset.state = 'idle';
}
inp.addEventListener('keydown', e => { if (e.key === 'Enter' && inp.value.trim()) { const c = inp.value.trim(); inp.value = ''; run(c); } });
</script></body></html>"""


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        cmd = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8").strip()
        if not any(p.match(cmd) for p in ALLOWED):
            self.send_response(400)
            self.end_headers()
            return
        argv = cmd.split()
        if argv[0] == "python":
            argv[0] = sys.executable
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        p = subprocess.Popen(argv, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        with open(os.path.join(REPO, "build", "console.log"), "ab") as log:
            log.write(b"$ " + cmd.encode() + b"\n")
            for ln in iter(p.stdout.readline, b""):
                log.write(ln)
                self.wfile.write(ln)
                self.wfile.flush()
            p.wait()
            log.write(b"exit %d\n" % p.returncode)
        self.wfile.write(b"\x00exit %d\n" % p.returncode)
        self.wfile.flush()


if __name__ == "__main__":
    os.makedirs(os.path.join(REPO, "build"), exist_ok=True)
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 4230
    http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
