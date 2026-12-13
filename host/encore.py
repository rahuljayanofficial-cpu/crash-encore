#!/usr/bin/env python3
"""Crash Encore host tool.

Builds the target programs with the QNX SDP 8.0 toolchain, puts them on a
QNX 8.0 target over ssh, and runs the flow:

  bench traffic -> the sample driver crashes -> its recorded messages are
  saved -> they are replayed into a fresh copy of the driver -> the crash
  line of both core files is read with the SDP's gdb and compared.

  python host/encore.py build
  python host/encore.py deploy
  python host/encore.py crash  RUN [--seed N] [--budget N]
  python host/encore.py replay RUN
  python host/encore.py show   RUN [--last N]
  python host/encore.py demo   RUN [--seed N]      (all of the above)

Everything a run produces goes to runs/RUN/ (encore.log is the record).

Settings (environment variables):
  ENCORE_TARGET   ssh user@host of the QNX target      (root@127.0.0.1)
  ENCORE_PORT     its ssh port                          (22)
  ENCORE_KEY      ssh private key for the target        (ssh's default)
  ENCORE_KNOWN_HOSTS  known_hosts file to use           (ssh's default)
  ENCORE_SDP_ENV  qnxsdp-env.bat (Windows) or qnxsdp-env.sh (Linux), used
                  when qcc is not already on PATH
  ENCORE_DUMPS    where dumper writes core files on the target (/var/dumper)
"""
import argparse
import gzip
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build" / "x86_64"
RUNS = REPO / "runs"
TDIR = "/tmp/encore"                 # where the programs live on the target
DEV = "/dev/sensbus"                 # the sample driver's path
PROGRAMS = ["busdrv", "busdrv-fixed", "bench", "encore_dump", "encore_replay"]

TARGET = os.environ.get("ENCORE_TARGET", "root@127.0.0.1")
PORT = os.environ.get("ENCORE_PORT", "22")
DUMPS = os.environ.get("ENCORE_DUMPS", "/var/dumper")
SDP_ENV = os.environ.get("ENCORE_SDP_ENV", "")

REC_HDR = struct.Struct("<QiiiHHIII")   # encore_rec_t without data[]; data at offset 36
IO_NAMES = {0x100: "open", 0x101: "read", 0x102: "write", 0x106: "devctl", 0x109: "lseek"}
DCMD_NAMES = {0x0541: "SET_CHANNELS", 0x0542: "SELECT"}


class Log:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, text):
        print(text)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def ssh_opts():
    o = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR"]
    if os.environ.get("ENCORE_KEY"):
        o += ["-i", os.environ["ENCORE_KEY"]]
    if os.environ.get("ENCORE_KNOWN_HOSTS"):
        o += ["-o", "UserKnownHostsFile=" + os.environ["ENCORE_KNOWN_HOSTS"]]
    return o


def clean(text):
    return "\n".join(l for l in text.splitlines() if not l.startswith("** ")).strip()


def on_target(cmd, check=True):
    """Run a shell command on the target; return (exit status, output)."""
    p = subprocess.run(["ssh", *ssh_opts(), "-p", PORT, TARGET, cmd],
                       capture_output=True, text=True)
    out = clean(p.stdout + p.stderr)
    if check and p.returncode != 0:
        sys.exit("target command failed (%d): %s\n%s" % (p.returncode, cmd, out))
    return p.returncode, out


def copy(src, dst):
    p = subprocess.run(["scp", "-O", "-q", *ssh_opts(), "-P", PORT, src, dst],
                       capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit("scp failed: %s -> %s\n%s" % (src, dst, clean(p.stderr)))


def sdp_dir():
    return Path(SDP_ENV).parent if SDP_ENV else None


def sdp_tool(name):
    if shutil.which(name):
        return name
    d = sdp_dir()
    for sub in ("host/win64/x86_64/usr/bin", "host/linux/x86_64/usr/bin"):
        for ext in (".exe", ""):
            if d and (d / sub / (name + ext)).exists():
                return str(d / sub / (name + ext))
    sys.exit("cannot find %s: put the SDP on PATH or set ENCORE_SDP_ENV" % name)


def build(_args=None):
    BUILD.mkdir(parents=True, exist_ok=True)
    cc = "qcc -Vgcc_ntox86_64 -g -O0 -Wall -Wextra -std=gnu11 -Iinclude -Isample"
    out = "build/x86_64"
    steps = [
        f"{cc} -c lib/encore_rec.c -o {out}/encore_rec.o",
        f"ntox86_64-ar rcs {out}/libencore.a {out}/encore_rec.o",
        f"{cc} -o {out}/busdrv sample/busdrv.c -L{out} -lencore",
        f"{cc} -DFIXED -o {out}/busdrv-fixed sample/busdrv.c -L{out} -lencore",
        f"{cc} -o {out}/bench sample/bench.c",
        f"{cc} -o {out}/encore_dump tools/encore_dump.c",
        f"{cc} -o {out}/encore_replay tools/encore_replay.c",
    ]
    chain = " && ".join(steps)
    if shutil.which("qcc"):
        cmd = ["sh", "-c", chain] if os.name != "nt" else ["cmd", "/c", chain]
    elif SDP_ENV and os.name == "nt":
        # one raw command line: a list would escape the quotes in a way cmd does not read
        cmd = f'cmd /c call "{SDP_ENV}" >nul && cd /d "{REPO}" && {chain}'
    elif SDP_ENV:
        cmd = ["bash", "-c", f'source "{SDP_ENV}" >/dev/null && cd "{REPO}" && {chain}']
    else:
        sys.exit("qcc is not on PATH; set ENCORE_SDP_ENV to the SDP's qnxsdp-env script")
    p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    print(clean(p.stdout + p.stderr) or "build: ok")
    if p.returncode != 0:
        sys.exit("build failed")
    print("built: " + ", ".join(PROGRAMS) + " in " + out)


def deploy(_args=None):
    on_target(f"mkdir -p {TDIR}")
    for name in PROGRAMS:
        copy(str(BUILD / name), f"{TARGET}:{TDIR}/{name}")
    on_target(f"chmod +x {TDIR}/*")
    print("deployed to %s:%s" % (TARGET, TDIR))


def stop_drivers():
    on_target("slay -f busdrv busdrv-fixed >/dev/null 2>&1; sleep 1; true", check=False)


def fetch_core(prog, dest):
    """Wait for dumper's core file of prog, copy it to dest (unzipped)."""
    for _ in range(40):
        rc, out = on_target(f"ls {DUMPS}/{prog}.core* 2>/dev/null", check=False)
        if rc == 0 and out:
            remote = out.split()[0]
            time.sleep(1)    # let dumper finish writing
            local = dest.with_suffix(".tmp")
            copy(f"{TARGET}:{remote}", str(local))
            on_target(f"rm -f {remote}", check=False)
            if remote.endswith(".gz"):
                dest.write_bytes(gzip.decompress(local.read_bytes()))
                local.unlink()
            else:
                local.replace(dest)
            return remote
        time.sleep(0.5)
    return None


def crash_line(binary, core):
    """The source line the program died on, read from its core file with gdb."""
    sysroot = (sdp_dir() / "target/qnx/x86_64").as_posix() if sdp_dir() else ""
    cmd = [sdp_tool("ntox86_64-gdb"), "-batch", "-nx"]
    if sysroot:
        cmd += ["-iex", "set sysroot " + sysroot]
    cmd += ["-ex", "bt 8", str(binary), str(core)]
    env = dict(os.environ)
    if sdp_dir():   # the SDP's gdb refuses to start without these
        env.setdefault("QNX_HOST", str(sdp_dir() / ("host/win64/x86_64" if os.name == "nt"
                                                     else "host/linux/x86_64")))
        env.setdefault("QNX_TARGET", str(sdp_dir() / "target/qnx"))
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    for line in p.stdout.splitlines():
        m = re.match(r"#\d+\s+(?:0x[0-9a-f]+ in )?(\S+) \(.*\) at (\S+):(\d+)", line)
        if m:
            return "%s() at %s:%s" % (m.group(1), Path(m.group(2)).name, m.group(3))
    return "unknown (gdb: %s)" % (clean(p.stdout + p.stderr).splitlines() or ["no output"])[-1]


def read_recs(path):
    data = Path(path).read_bytes()
    magic, slots, slot_size, nxt = struct.unpack_from("<8sIIQ", data, 0)
    mount = data[24:152].split(b"\0")[0].decode()
    recs = []
    for i in range(slots):
        off = 256 + i * slot_size
        seq, pid, coid, scoid, typ, sub, ln, stored, _ = REC_HDR.unpack_from(data, off)
        recs.append(dict(n=i + 1, seq=seq, pid=pid, coid=coid, type=typ, subtype=sub,
                         len=ln, data=data[off + 36: off + 36 + stored]))
    return mount, nxt, recs


def describe(r):
    kind = IO_NAMES.get(r["type"], "type 0x%x" % r["type"])
    d = r["data"]
    if r["type"] == 0x106 and len(d) >= 20:
        dcmd, = struct.unpack_from("<i", d, 4)
        arg, = struct.unpack_from("<i", d, 16)
        kind = "devctl %s(%d)" % (DCMD_NAMES.get(dcmd & 0xFFFF, "0x%x" % (dcmd & 0xFFFF)), arg)
    elif r["type"] in (0x101, 0x102) and len(d) >= 8:
        kind += " %d bytes" % struct.unpack_from("<I", d, 4)[0]
    return "#%-5d client %d fd %d  %s" % (r["n"], r["pid"], r["coid"], kind)


def show(args):
    mount, nxt, recs = read_recs(RUNS / args.run / "messages.rec")
    print("%d messages saved for %s (%d recorded in all); the last %d:" %
          (len(recs), mount, nxt, min(args.last, len(recs))))
    for r in recs[-args.last:]:
        print("  " + describe(r))


def crash(args):
    run = RUNS / args.run
    log = Log(run / "encore.log")
    log("== crash: bench traffic against the sample driver (seed %d)" % args.seed)
    stop_drivers()
    on_target(f"rm -f {DUMPS}/busdrv.core*", check=False)
    on_target(f"cd {TDIR} && (./busdrv {DEV} >busdrv.out 2>&1 &); sleep 1; ls {DEV}")
    rc, out = on_target(f"{TDIR}/bench {DEV} {args.seed} {args.budget}", check=False)
    log(out)
    if rc != 3:
        log("the driver did not crash within the budget")
        return False
    remote = fetch_core("busdrv", run / "crash.core")
    log("core file: %s" % (remote or "none found in " + DUMPS))
    rc, out = on_target(f"{TDIR}/encore_dump busdrv {TDIR}/{args.run}.rec")
    log(out)
    copy(f"{TARGET}:{TDIR}/{args.run}.rec", str(run / "messages.rec"))
    if remote:
        log("crash line, from the core file: " + crash_line(BUILD / "busdrv", run / "crash.core"))
    return bool(remote)


def replay(args):
    run = RUNS / args.run
    log = Log(run / "encore.log")
    log("== replay: the saved messages into a fresh copy of the driver")
    stop_drivers()
    on_target(f"rm -f {DUMPS}/busdrv.core*", check=False)
    copy(str(run / "messages.rec"), f"{TARGET}:{TDIR}/{args.run}.rec")
    rc, out = on_target(f"{TDIR}/encore_replay {TDIR}/{args.run}.rec -- {TDIR}/busdrv {DEV}",
                        check=False)
    log(out)
    if rc == 2:
        log("the crash did not come back; the last messages before it were:")
        _, _, recs = read_recs(run / "messages.rec")
        for r in recs[-10:]:
            log("  " + describe(r))
        return False
    if rc != 0:
        log("replay failed (exit %d)" % rc)
        return False
    remote = fetch_core("busdrv", run / "replay.core")
    log("core file: %s" % (remote or "none found in " + DUMPS))
    first = crash_line(BUILD / "busdrv", run / "crash.core")
    again = crash_line(BUILD / "busdrv", run / "replay.core") if remote else "unknown"
    log("crash line, original core: " + first)
    log("crash line, replay core:   " + again)
    same = first == again and not first.startswith("unknown")
    log("same line: %s" % ("yes" if same else "NO"))
    return same


def demo(args):
    build()
    deploy()
    if crash(args):
        replay(args)


def main():
    ap = argparse.ArgumentParser(description="Crash Encore host tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build").set_defaults(fn=build)
    sub.add_parser("deploy").set_defaults(fn=deploy)
    for name, fn in (("crash", crash), ("replay", replay), ("demo", demo), ("show", show)):
        p = sub.add_parser(name)
        p.add_argument("run")
        p.add_argument("--seed", type=int, default=1)
        p.add_argument("--budget", type=int, default=200000)
        p.add_argument("--last", type=int, default=12)
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
