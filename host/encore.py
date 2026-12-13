#!/usr/bin/env python3
"""Crash Encore host tool.

Builds the target programs with the QNX SDP 8.0 toolchain, puts them on a
QNX 8.0 target over ssh, and runs the flow:

  bench traffic -> the sample driver crashes -> its recorded messages are
  saved -> they are replayed into a fresh copy until it dies at the same
  line (read from both core files with the SDP's gdb) -> the replay is
  shrunk to the fewest messages that still do that -> the shortest replay
  is written as a C test in the driver's test suite (sample/tests/).

  python host/encore.py build                compile everything, sample/tests/*.c too
  python host/encore.py deploy               copy the programs to the target
  python host/encore.py crash RUN [--seed N] bench traffic until the sample driver crashes
  python host/encore.py replay RUN [--driver D]   bring the crash back from the saved messages
  python host/encore.py shrink RUN           the fewest messages that still crash it there
  python host/encore.py writetest RUN        write sample/tests/encore_RUN.c
  python host/encore.py test RUN             run that test on busdrv and on busdrv-fixed
  python host/encore.py show RUN [--last N]  list the saved messages
  python host/encore.py all --seeds 1 2 3    all of it for each seed, plus runs/REPORT.md

Everything a run produces goes to runs/RUN/ (encore.log, REPORT.md).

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
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build" / "x86_64"
RUNS = REPO / "runs"
TESTS = REPO / "sample" / "tests"
TDIR = "/tmp/encore"                 # where the programs live on the target
DEV = "/dev/sensbus"                 # the sample driver's path
PROGRAMS = ["busdrv", "busdrv-fixed", "bench", "encore_dump", "encore_replay"]

TARGET = os.environ.get("ENCORE_TARGET", "root@127.0.0.1")
PORT = os.environ.get("ENCORE_PORT", "22")
DUMPS = os.environ.get("ENCORE_DUMPS", "/var/dumper")
SDP_ENV = os.environ.get("ENCORE_SDP_ENV", "")

REC_HDR = struct.Struct("<QiiiHHIII")   # encore_rec_t; its data[] starts at byte 36
IO_CONNECT, IO_READ, IO_WRITE, IO_DEVCTL, IO_CLOSE = 0x100, 0x101, 0x102, 0x106, 0x116
CONNECT_OPEN = 2                        # _IO_CONNECT_OPEN
IO_NAMES = {IO_READ: "read", IO_WRITE: "write", IO_DEVCTL: "devctl", IO_CLOSE: "close",
            0x109: "lseek"}
ACCMODE = {1: "O_RDONLY", 2: "O_WRONLY", 3: "O_RDWR"}   # a connect's ioflag holds O_ACCMODE + 1
NAMES = {}                              # devctl command names, from the driver's header

# Shell snippets for the target: make sure no copy of the driver still serves
# its path, and wait for dumper's core file of a program (prints its path).
FREE = (f"for i in 1 2 3 4 5; do ls /dev | grep -qx {Path(DEV).name} || break; "
        f"slay -f busdrv busdrv-fixed >/dev/null 2>&1; sleep 1; done; ")
WAIT_UP = f"for i in 1 2 3 4 5; do ls /dev | grep -qx {Path(DEV).name} && break; sleep 1; done; "


def wait_core(prog):
    return (f"for i in 1 2 3 4 5 6 7 8 9 10; do ls {DUMPS}/{prog}.core* 2>/dev/null && break; "
            f"sleep 1; done; sleep 1")


class Log:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, text):
        print(text, flush=True)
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


def split_cores(out):
    """Separate core-file paths printed by wait_core() from the other output."""
    lines = out.splitlines()
    cores = [l for l in lines if l.startswith(DUMPS + "/")]
    return "\n".join(l for l in lines if l not in cores), cores


def copy(src, dst):
    p = subprocess.run(["scp", "-O", "-q", *ssh_opts(), "-P", PORT, src, dst],
                       capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit("scp failed: %s -> %s\n%s" % (src, dst, clean(p.stderr)))


def get_core(remote, dest):
    local = dest.with_suffix(".tmp")
    copy(f"{TARGET}:{remote}", str(local))
    if remote.endswith(".gz"):
        dest.write_bytes(gzip.decompress(local.read_bytes()))
        local.unlink()
    else:
        local.replace(dest)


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


def dcmd_names(header):
    """devctl command names from a driver header: #define X __DIOT(_DCMD_MISC, 0x41, int)."""
    classes, names, path = {"_DCMD_MISC": 0x05}, {}, Path(header or "-")
    if path.is_file():
        for m in re.finditer(r"#define\s+(\w+)\s+__DIO[TF]{0,2}\(\s*(\w+)\s*,\s*(\w+)",
                             path.read_text()):
            cls = classes.get(m.group(2))
            if cls is None and m.group(2)[0].isdigit():
                cls = int(m.group(2), 0)
            if cls is not None:
                names[(cls << 8) | int(m.group(3), 0)] = m.group(1)
    return names


def build(_args=None):
    (BUILD / "tests").mkdir(parents=True, exist_ok=True)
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
    ] + [f"{cc} -o {out}/tests/{t.stem} sample/tests/{t.name}" for t in sorted(TESTS.glob("*.c"))]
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
    print("built %d programs in %s" % (len(steps) - 2, out))


def deploy(_args=None):
    on_target(f"mkdir -p {TDIR}/tests")
    for name in PROGRAMS:
        copy(str(BUILD / name), f"{TARGET}:{TDIR}/{name}")
    for t in sorted((BUILD / "tests").glob("*")):
        copy(str(t), f"{TARGET}:{TDIR}/tests/{t.name}")
    on_target(f"chmod +x {TDIR}/* {TDIR}/tests/* 2>/dev/null; true")
    print("deployed to %s:%s" % (TARGET, TDIR))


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
    _, slots, slot_size, nxt = struct.unpack_from("<8sIIQ", data, 0)
    mount = data[24:152].split(b"\0")[0].decode()
    recs = []
    for i in range(slots):
        off = 256 + i * slot_size
        seq, pid, coid, _, typ, sub, ln, stored, _ = REC_HDR.unpack_from(data, off)
        recs.append(dict(n=i + 1, seq=seq, pid=pid, coid=coid, type=typ, subtype=sub,
                         len=ln, data=data[off + 36: off + 36 + stored]))
    return mount, nxt, recs


def what(r):
    """A message in words: 'write 24 bytes', 'devctl BUS_SELECT(6)', ..."""
    d, t = r["data"], r["type"]
    if t == IO_DEVCTL and len(d) >= 16:
        dcmd, nbytes = struct.unpack_from("<iI", d, 4)
        name = NAMES.get(dcmd & 0xFFFF, "0x%x" % (dcmd & 0xFFFFFFFF)).replace("DCMD_", "")
        arg = struct.unpack_from("<i", d, 16)[0] if nbytes == 4 and len(d) >= 20 else None
        return "devctl %s%s" % (name, "" if arg is None else "(%d)" % arg)
    if t in (IO_READ, IO_WRITE) and len(d) >= 8:
        return "%s %d bytes" % (IO_NAMES[t], struct.unpack_from("<I", d, 4)[0])
    if t == IO_CONNECT:
        return "open" if r["subtype"] == CONNECT_OPEN else "connect (kind %d)" % r["subtype"]
    return IO_NAMES.get(t, "message type 0x%x" % t)


def describe(r):
    return "#%-5d pid %d fd %d: %s" % (r["n"], r["pid"], r["coid"], what(r))


def show(args):
    mount, nxt, recs = read_recs(RUNS / args.run / "messages.rec")
    print("%d messages saved for %s (%d recorded in all); the last %d:" %
          (len(recs), mount, nxt, min(args.last, len(recs))))
    for r in recs[-args.last:]:
        print("  " + describe(r))


def crash(args):
    """Bench traffic until the sample driver crashes; keep its core and its messages."""
    run = RUNS / args.run
    log = Log(run / "encore.log")
    log("== crash: bench traffic against the sample driver (seed %d)" % args.seed)
    on_target(FREE + f"rm -f {DUMPS}/busdrv.core*; cd {TDIR} && "
              f"(./busdrv {DEV} >busdrv.out 2>&1 &); " + WAIT_UP + "true")
    rc, out = on_target(f"{TDIR}/bench {DEV} {args.seed} {args.budget}; rc=$?; "
                        f"if [ $rc = 3 ]; then {wait_core('busdrv')}; fi; exit $rc", check=False)
    out, cores = split_cores(out)
    log(out)
    if rc != 3 or not cores:
        log("the driver did not crash within the budget" if rc != 3 else
            "no core file appeared in " + DUMPS)
        return None
    get_core(cores[-1], run / "crash.core")
    log("core file: " + cores[-1])
    ops = int(re.search(r"after (\d+) client operations", out).group(1))
    _, dump = on_target(f"{TDIR}/encore_dump busdrv {TDIR}/{args.run}.rec")
    log(dump)
    copy(f"{TARGET}:{TDIR}/{args.run}.rec", str(run / "messages.rec"))
    line = crash_line(BUILD / "busdrv", run / "crash.core")
    log("crash line, from the core file: " + line)
    m = re.search(r"saved (\d+) messages .*?\((\d+) recorded", dump)
    return dict(ops=ops, saved=int(m.group(1)), recorded=int(m.group(2)), line=line)


def replay_on_target(run, driver="busdrv", keep=None):
    """Replay run's saved messages (or only those numbered in keep) into a fresh
    copy of driver. Returns (exit status, output, local core file or None)."""
    pre, karg = FREE + f"rm -f {DUMPS}/{driver}.core*; ", ""
    if keep is not None:
        pre += f"echo {' '.join(map(str, keep))} > {TDIR}/keep; "
        karg = f"-k {TDIR}/keep "
    rc, out = on_target(pre + f"{TDIR}/encore_replay {TDIR}/{run}.rec {karg}-- {TDIR}/{driver} {DEV}; "
                        f"rc=$?; if [ $rc = 0 ]; then {wait_core(driver)}; fi; exit $rc", check=False)
    out, cores = split_cores(out)
    core = None
    if rc == 0 and cores:
        core = RUNS / run / "try.core"
        get_core(cores[-1], core)
    return rc, out, core


def replay(args, tries=3):
    """Bring the crash back: replay up to `tries` times until a fresh copy dies at the
    same line. If it never does, say so and hand over the last messages."""
    run = RUNS / args.run
    log = Log(run / "encore.log")
    log("== replay: the saved messages into a fresh copy of %s" % args.driver)
    copy(str(run / "messages.rec"), f"{TARGET}:{TDIR}/{args.run}.rec")
    want = crash_line(BUILD / "busdrv", run / "crash.core")
    for attempt in range(1, tries + 1):
        rc, out, core = replay_on_target(args.run, args.driver)
        log(out)
        if rc == 0 and core:
            again = crash_line(BUILD / args.driver, core)
            log("crash line, original core: " + want)
            log("crash line, replay core:   " + again)
            if again == want:
                log("same line: yes, on replay %d" % attempt)
                return dict(attempts=attempt)
            log("same line: no")
        elif rc != 2:
            log("replay failed (exit %d)" % rc)
            return None
    _, _, recs = read_recs(run / "messages.rec")
    last = [describe(r) for r in recs[-args.last:]]
    (run / "last-messages.txt").write_text(
        "The crash did not come back in %d replays into %s. The last %d messages it received:\n%s\n"
        % (tries, args.driver, len(last), "\n".join(last)))
    log("the crash did not come back in %d replays; the last %d messages before it "
        "(also in runs/%s/last-messages.txt):" % (tries, len(last), args.run))
    for line in last:
        log("  " + line)
    return None


def shrink(args):
    """Drop messages while a fresh copy still dies at the same line (delta debugging)."""
    run = RUNS / args.run
    log = Log(run / "encore.log")
    _, _, recs = read_recs(run / "messages.rec")
    want = crash_line(BUILD / "busdrv", run / "crash.core")
    copy(str(run / "messages.rec"), f"{TARGET}:{TDIR}/{args.run}.rec")
    log("== shrink: drop messages while a fresh copy still dies at %s" % want)
    seen, count = {}, [0]

    def dies_there(keep):
        key = tuple(keep)
        if key not in seen:
            count[0] += 1
            rc, _, core = replay_on_target(args.run, keep=keep)
            seen[key] = rc == 0 and core is not None and crash_line(BUILD / "busdrv", core) == want
        return seen[key]

    # The messages after the one the driver died on cannot matter.
    count[0] += 1
    rc, out, core = replay_on_target(args.run)
    m = re.search(r"file message (\d+)", out)
    if rc != 0 or not m or not core or crash_line(BUILD / "busdrv", core) != want:
        log("the full replay does not die at that line, so there is nothing to shrink\n" + out)
        return None
    items = list(range(1, int(m.group(1)) + 1))
    n = 2
    while len(items) >= 2:
        size = -(-len(items) // n)
        for start in range(0, len(items), size):
            rest = items[:start] + items[start + size:]
            if dies_there(rest):
                items, n = rest, max(n - 1, 2)
                print("  %d messages left, the crash still comes back (replay run %d)"
                      % (len(items), count[0]), flush=True)
                break
        else:
            if n >= len(items):
                break
            n = min(2 * n, len(items))
    (run / "shortest.keep").write_text("\n".join(map(str, items)) + "\n")
    log("replay length: %d messages before shrinking, %d after (%d replay runs while shrinking)"
        % (len(recs), len(items), count[0]))
    conn = {}
    steps = []
    for i in items:
        r = recs[i - 1]
        k = conn.setdefault((r["pid"], r["coid"]), len(conn) + 1)
        steps.append("%s on connection %d (recorded message #%d)" % (what(r), k, r["seq"]))
        log("  " + describe(r))
    return dict(before=len(recs), after=len(items), tries=count[0], steps=steps)


def c_bytes(name, data):
    rows = [", ".join("0x%02x" % b for b in data[i:i + 12]) for i in range(0, len(data), 12)]
    return "static unsigned char %s[] = {\n    %s\n};" % (name, ",\n    ".join(rows) or "0")


def writetest(args):
    """Write the shortest replay as a C test in the driver's test suite."""
    run = RUNS / args.run
    keep = [int(x) for x in (run / "shortest.keep").read_text().split()]
    mount, _, recs = read_recs(run / "messages.rec")
    line = crash_line(BUILD / "busdrv", run / "crash.core")
    name = "encore_" + args.run
    fds, opened, data, body, need_buf = {}, set(), [], [], False
    for step, n in enumerate(keep, 1):
        r = recs[n - 1]
        d, t = r["data"], r["type"]
        fd = fds.setdefault((r["pid"], r["coid"]), "fd%d" % (len(fds) + 1))
        body.append("")
        body.append("    /* step %d of %d (recorded message #%d): %s */" % (step, len(keep), r["seq"], what(r)))
        body.append("    step = %d;" % step)
        if t == IO_CONNECT and r["subtype"] == CONNECT_OPEN and len(d) > 40:
            ioflag = struct.unpack_from("<I", d, 20)[0]
            rel = d[40:].split(b"\0")[0].decode(errors="replace")
            if fd in opened:
                body.append("    close(%s);" % fd)
            body.append("    %s = open(DRIVER_PATH%s, %s);" % (fd, ' "/%s"' % rel if rel else "",
                                                             ACCMODE.get(ioflag & 3, "O_RDWR")))
            body.append("    check(%s == -1);" % fd)
            opened.add(fd)
            continue
        if t == IO_CONNECT:
            body.append("    /* not sent: connect messages of this kind are not replayed */")
            continue
        if fd not in opened:
            body.append("    %s = open(DRIVER_PATH, O_RDWR);   /* its open came before the recording */"
                        % fd)
            opened.add(fd)
        whole = r["len"] == len(d)
        if t == IO_CLOSE:
            body.append("    check(close(%s) == -1);" % fd)
            body.append("    %s = -1;" % fd)
            opened.discard(fd)
        elif t == IO_WRITE and whole and len(d) >= 16:
            nbytes = struct.unpack_from("<I", d, 4)[0]
            data.append(c_bytes("d%d" % step, d[16:16 + nbytes]))
            body.append("    check(write(%s, d%d, sizeof d%d) == -1);" % (fd, step, step))
        elif t == IO_READ and len(d) >= 8:
            need_buf = True
            nbytes = min(struct.unpack_from("<I", d, 4)[0], 4096)
            body.append("    check(read(%s, buf, %d) == -1);" % (fd, nbytes))
        elif t == IO_DEVCTL and whole and len(d) >= 16:
            dcmd, nbytes = struct.unpack_from("<iI", d, 4)
            cmd = NAMES.get(dcmd & 0xFFFF) or "(int)0x%08x" % (dcmd & 0xFFFFFFFF)
            if nbytes:
                data.append(c_bytes("d%d" % step, d[16:16 + nbytes]))
                body.append("    check(devctl(%s, %s, d%d, sizeof d%d, NULL) != EOK);"
                            % (fd, cmd, step, step))
            else:
                body.append("    check(devctl(%s, %s, NULL, 0, NULL) != EOK);" % (fd, cmd))
        else:   # any other message: the recorded bytes, as they were sent
            need_buf = True
            data.append(c_bytes("d%d" % step, d))
            body.append("    check(MsgSend(%s, d%d, sizeof d%d, buf, sizeof buf) == -1);" % (fd, step, step))
    header = Path(args.header)
    src = [
        "/*",
        " * %s: written by Crash Encore from run \"%s\"." % (name, args.run),
        " *",
        " * The driver at %s crashed in %s. Of the %d messages it" % (mount, line, len(recs)),
        " * had recorded, these %d still crash a fresh copy at that line." % len(keep),
        " * Start the driver, then run this test:",
        " *   exit 0, \"passes\": the driver lived through every step;",
        " *   exit 1, \"FAILS\":  the driver died during the steps.",
        " */",
        "#include <devctl.h>", "#include <errno.h>", "#include <fcntl.h>", "#include <stdio.h>",
        "#include <stdlib.h>", "#include <unistd.h>", "#include <sys/neutrino.h>",
    ] + (['#include "%s"' % header.name] if header.exists() else []) + [
        "",
        "#define TEST \"%s\"" % name,
        "#define DRIVER_PATH \"%s\"" % mount,
        "#define STEPS %d" % len(keep),
        "",
        "static int step;",
    ] + (["static char buf[4096];"] if need_buf else []) + [""] + data + [
        "",
        "/* Stop with FAILS once the driver is gone. A failed call gives it up to 2 s to go. */",
        "static void check(int failed)",
        "{",
        "    for (int t = 0; t <= (failed ? 200 : 0); t++) {",
        "        if (access(DRIVER_PATH, F_OK) == -1) {",
        "            printf(\"%s: FAILS, the driver died at step %d of %d\\n\", TEST, step, STEPS);",
        "            exit(1);",
        "        }",
        "        if (failed)",
        "            usleep(10000);",
        "    }",
        "}",
        "",
        "int main(void)",
        "{",
        "    int %s;" % ", ".join("%s = -1" % v for v in fds.values()),
    ] + body + [
        "",
        "    for (int t = 0; t < 100; t++) {   /* a crash just after the last step still counts */",
        "        check(0);",
        "        usleep(10000);",
        "    }",
        "    printf(\"%s: passes, the driver lived through all %d steps\\n\", TEST, STEPS);",
        "    return 0;",
        "}",
    ]
    TESTS.mkdir(parents=True, exist_ok=True)
    out = TESTS / (name + ".c")
    out.write_text("\n".join(src) + "\n")
    Log(run / "encore.log")("test written: sample/tests/%s (%d steps)" % (out.name, len(keep)))
    return out


def test(args, build_first=True):
    """Build and deploy the written test, then run it against the buggy driver and the fixed one."""
    run = RUNS / args.run
    log = Log(run / "encore.log")
    name = "encore_" + args.run
    if build_first:
        build()
        deploy()
    log("== test: %s against busdrv and busdrv-fixed" % name)
    result = {}
    for drv, key in (("busdrv", "test_busdrv"), ("busdrv-fixed", "test_fixed")):
        rc, out = on_target(FREE + f"cd {TDIR} && (ENCORE_NAME=test ./{drv} {DEV} >/dev/null 2>&1 &); "
                            + WAIT_UP + f"./tests/{name}; rc=$?; slay -f {drv} >/dev/null 2>&1; "
                            f"sleep 1; rm -f {DUMPS}/{drv}.core*; exit $rc", check=False)
        log("on %s: %s (exit %d)" % (drv, out, rc))
        m = re.search(r"died at step \d+ of \d+", out)
        result[key] = ("fails: the driver " + m.group(0)[0:] if rc == 1 and m else
                       "passes" if rc == 0 else "error (exit %d)" % rc)
    return result


def run_report(info):
    run = RUNS / info["run"]
    lines = [
        "# Crash Encore: run %s" % info["run"], "",
        "| | |", "|---|---|",
        "| Driver | busdrv at %s |" % DEV,
        "| Crash | %s, after %d client operations of bench traffic |" % (info["line"], info["ops"]),
        "| Messages kept through the crash | %d of %d recorded |" % (info["saved"], info["recorded"]),
        "| Crash brought back | on replay %d, at the same line |" % info["attempts"],
        "| Shortest replay | %d of %d messages (%d replay runs to find it) |"
        % (info["after"], info["before"], info["tries"]),
        "| Test written | sample/tests/encore_%s.c |" % info["run"],
        "| Test on busdrv | %s |" % info.get("test_busdrv", "not run"),
        "| Test on busdrv-fixed | %s |" % info.get("test_fixed", "not run"),
        "", "## The shortest replay", "",
    ] + ["%d. %s" % (i, s) for i, s in enumerate(info["steps"], 1)]
    (run / "REPORT.md").write_text("\n".join(lines) + "\n")


def all_runs(args):
    """The whole flow for each seed, the path where the crash does not come
    back, and runs/REPORT.md."""
    build()
    deploy()
    rows = []
    for seed in args.seeds:
        a = argparse.Namespace(**vars(args))
        a.run, a.seed, a.driver = "seed%d" % seed, seed, "busdrv"
        shutil.rmtree(RUNS / a.run, ignore_errors=True)
        info = dict(seed=seed, run=a.run)
        rows.append(info)
        for step, note in ((crash, "no crash within the budget"),
                           (replay, "the crash did not come back"),
                           (shrink, "the replay could not be shrunk")):
            got = step(a)
            if got is None:
                info["note"] = note
                break
            info.update(got)
        else:
            writetest(a)
    build()
    deploy()
    for info in rows:
        if "steps" in info:
            info.update(test(argparse.Namespace(**dict(vars(args), run=info["run"])), build_first=False))
            run_report(info)
    # The path where the crash does not come back: seed 1's messages into the fixed driver.
    a = argparse.Namespace(**dict(vars(args), run=rows[0]["run"], driver="busdrv-fixed"))
    never = "saved" in rows[0] and replay(a) is None
    lines = [
        "# Crash Encore: counted runs", "",
        "Each seed drives the sample driver (busdrv) with bench traffic from three clients until "
        "it crashes; Crash Encore then brings the crash back from the recorded messages, shrinks "
        "the replay and writes it as a test. All numbers are counts from these runs.", "",
        "| Seed | Client operations before the crash | Messages kept | Replays to bring it back "
        "| Replay length before -> after | Replay runs while shrinking | Test on busdrv "
        "| Test on busdrv-fixed |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i in rows:
        if "steps" in i:
            lines.append("| %d | %d | %d of %d | %d | %d -> %d | %d | %s | %s |" % (
                i["seed"], i["ops"], i["saved"], i["recorded"], i["attempts"], i["before"],
                i["after"], i["tries"], i.get("test_busdrv", "-"), i.get("test_fixed", "-")))
        else:
            lines.append("| %d | %s | | | | | | |" % (i["seed"], i.get("note", "?")))
    lines += ["", "Crash line in every run, from the core files: " +
              ", ".join(sorted({i["line"] for i in rows if "line" in i})), ""]
    if never:
        lines += ["When the crash does not come back: seed %d's messages replayed into busdrv-fixed "
                  "3 times; the driver lived through them every time, so Crash Encore said so and "
                  "handed over the last messages (runs/%s/last-messages.txt)." %
                  (rows[0]["seed"], rows[0]["run"]), ""]
    (RUNS / "REPORT.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main():
    global NAMES
    ap = argparse.ArgumentParser(description="Crash Encore host tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build").set_defaults(fn=build)
    sub.add_parser("deploy").set_defaults(fn=deploy)
    for name, fn in (("crash", crash), ("replay", replay), ("shrink", shrink),
                     ("writetest", writetest), ("test", test), ("show", show), ("all", all_runs)):
        p = sub.add_parser(name)
        if name != "all":
            p.add_argument("run")
        p.add_argument("--seed", type=int, default=1)
        p.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
        p.add_argument("--budget", type=int, default=200000)
        p.add_argument("--last", type=int, default=12)
        p.add_argument("--driver", default="busdrv")
        p.add_argument("--header", default=str(REPO / "sample" / "busdrv.h"))
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    NAMES = dcmd_names(getattr(args, "header", ""))
    args.fn(args)


if __name__ == "__main__":
    main()
