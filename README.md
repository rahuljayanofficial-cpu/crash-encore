# Crash Encore

**A QNX 8.0 driver crash seen once becomes a short replay that crashes it every time, and stays in the driver's test suite.**

A driver runs for hours on the test bench, then crashes. The core file says where it died, but not what it was
asked to do before, so nobody can make it crash again or tell whether a fix worked. Crash Encore keeps what the
driver was asked: in QNX every client request reaches a resource manager as a message, so the messages a driver
received are its whole input from its clients.

**Video:** https://youtu.be/cBDKYXWcWsI, under two minutes. It shows one real run on the QNX 8.0 target from start to end: the
bench crash, a fresh copy of the driver crashing at the same line on the first replay, 939 messages shrunk to 4, and
the new test failing on the buggy driver and passing on the fixed one. That run's log is
[`runs/film/encore.log`](runs/film/encore.log); it was filmed with `host/console.py` (see Build and run).

## How it works

1. **Record.** A small library linked into the driver (`lib/encore_rec.c`) copies every incoming message into a
   ring of the last 4096 messages in shared memory, `/dev/shmem/encore.<name>`. The ring is not owned by the
   driver process, so it is still there after the driver crashes. Recording is a copy into a bounded ring: it never
   waits, so the driver's replies are never held up.
2. **Save.** After a crash, `encore_dump` saves the ring to a file, oldest message first.
3. **Bring it back.** `encore_replay` starts a fresh copy of the driver and sends it the saved messages again, in
   their recorded order, until it dies. The host tool reads the crash line from the original core file and from the
   replay's core file with the SDP's gdb, and compares them.
4. **Shrink.** Delta debugging drops messages while a fresh copy still dies at that same line; each try is a real
   replay on the target, judged by its own core file.
5. **Keep it.** The shortest replay is written as a plain C test in the driver's suite (`sample/tests/`). It needs
   no Crash Encore at run time, fails while the bug is there, and passes once it is fixed.

If the crash does not come back (it needed hardware state, interrupts or timing), Crash Encore says so and hands
over the last messages the driver received (`runs/<run>/last-messages.txt`).

## A run

`python host/encore.py all --seeds 1 2 3` drives the sample driver with bench traffic from three clients until it
crashes, then runs every step above. Its summary is [`runs/REPORT.md`](runs/REPORT.md); each run has a report
(`runs/seed1/REPORT.md`) and the full log (`runs/seed1/encore.log`). All numbers there are counts from those runs.

| Seed | Client operations before the crash | Messages kept | Replays to bring it back | Replay length before -> after | Replay runs while shrinking | Test on busdrv | Test on busdrv-fixed |
|---|---|---|---|---|---|---|---|
| 1 | 934 | 939 of 939 | 1 | 939 -> 4 | 56 | fails: the driver died at step 4 of 4 | passes |
| 2 | 70 | 74 of 74 | 1 | 74 -> 3 | 27 | fails: the driver died at step 3 of 3 | passes |
| 3 | 231 | 237 of 237 | 1 | 237 -> 4 | 34 | fails: the driver died at step 4 of 4 | passes |

Every crash, original and replayed, was at `io_write() at busdrv.c:67` (from the core files). Seed 1's shortest replay:
set the bus to 8 channels, select channel 7, shrink to 7 channels, write a frame.

The run in the video, [`runs/film/encore.log`](runs/film/encore.log), is seed 1 again, one command at a time: the
same 939 messages kept, the same crash line, back on the first replay, the same 4 messages after 56 replay runs, and
its test, `sample/tests/encore_film.c`, fails on `busdrv` and passes on `busdrv-fixed`.

The sample driver, `sample/busdrv.c`, is a sensor-bus resource manager with a real bug that only shows under one
order of requests, possibly from different clients: select a channel, shrink the channel table below it, then
write. `busdrv-fixed` is the same source built with `-DFIXED`.

## Build and run

Needs: QNX SDP 8.0 (qcc 12.2.0, `ntox86_64-gdb`), a QNX 8.0 x86_64 target with ssh and `dumper` running (we use
the QEMU image made by the SDP's `mkqnximage --type=qemu --arch=x86_64`), Python 3.9+ and ssh/scp on the host.

    # Windows: the SDP environment script; Linux: source qnxsdp-env.sh first instead
    set ENCORE_SDP_ENV=C:\path\to\qnx800\qnxsdp-env.bat
    set ENCORE_PORT=22                  & rem the target's ssh port
    set ENCORE_KEY=C:\path\to\target_key

    python host/encore.py build           # qcc builds everything into build/x86_64
    python host/encore.py all --seeds 1 2 3

Step by step: `deploy`, `crash RUN --seed N`, `replay RUN`, `shrink RUN`, `writetest RUN`, `test RUN` (builds and
deploys the new test, then runs it on both drivers), `show RUN`. `replay RUN --driver busdrv-fixed` shows the path where the crash
does not come back.

`python host/console.py` serves http://127.0.0.1:4230/, a terminal page in large type for the video: type one of
these commands (for example `python host/encore.py crash film --seed 1`) and it shows the output as it comes, with the
key numbers repeated in tiles. It accepts only `host/encore.py` subcommands and one `grep`.

### Using it in your own resource manager

    #include "encore.h"                      /* link with build/x86_64/libencore.a */
    resmgr_attach(dpp, &rattr, path, ...);
    encore_rec_init("mydriver", path);       /* ring /dev/shmem/encore.mydriver */
    for (;;) {
        ctp = dispatch_block(ctp);
        encore_record(ctp);                  /* before the handler runs */
        dispatch_handler(ctp);
    }

`ENCORE_NAME` renames the ring and `ENCORE_OFF` turns recording off. When the driver restarts (for example under
SLM), a ring that still holds messages is first copied to `encore.<name>.prev`.

## How it uses QNX 8.0 (evidence)

| QNX feature | File and function | What happens |
|---|---|---|
| Resource-manager framework | `sample/busdrv.c`: `main()` (`resmgr_attach()`, `dispatch_block()`, `dispatch_handler()`), `io_write()`, `io_read()`, `io_devctl()` | the sample driver, a user-space process serving `/dev/sensbus` |
| Native message passing, receive side | `lib/encore_rec.c`: `encore_record()` | reads `ctp->info` (`pid`, `coid`, `scoid`, `msglen`, `srcmsglen`) and copies the message; the part not yet received is copied with `MsgRead()` |
| Shared memory outliving a process | `lib/encore_rec.c`: `encore_rec_init()`, `map_ring()` | `shm_open()` + `mmap()` of `/dev/shmem/encore.<name>`; `encore_dump` maps it after the crash |
| Native message passing, send side | `tools/encore_replay.c`: `main()` | each recorded I/O message is sent again byte for byte with `MsgSend()` on a file descriptor (a QNX connection) |
| Connect messages | `tools/encore_replay.c`, `host/encore.py`: `writetest()` | opens are rebuilt from `struct _io_connect` (`path`, `ioflag` = `O_ACCMODE` + 1) |
| devctl | `sample/busdrv.h` (`__DIOT()`), `sample/busdrv.c` (`_DEVCTL_DATA()`) | the commands whose order triggers the bug; the host names them from the header |
| Core files | target `dumper`, `host/encore.py`: `crash_line()` | `/var/dumper/busdrv.core`, read with the SDP's `ntox86_64-gdb` |
| Process isolation | `tools/encore_replay.c` (`fork()`, `execv()`, `waitpid()`) | the driver crashes alone; a fresh copy starts for every replay, many times while shrinking |

Lines from `runs/seed1/encore.log` that show it working:

    encore_dump: saved 939 messages from /encore.busdrv (939 recorded since the driver started, 0 not usable), driver path /dev/sensbus
    crash line, from the core file: io_write() at busdrv.c:67
    encore_replay: the driver died at replayed message 938 of 939 (file message 939, recorded #939, type 0x102), ended by signal 11 (segmentation violation)
    same line: yes, on replay 1
    replay length: 939 messages before shrinking, 4 after (56 replay runs while shrinking)
    on busdrv: encore_seed1: FAILS, the driver died at step 4 of 4 (exit 1)
    on busdrv-fixed: encore_seed1: passes, the driver lived through all 4 steps (exit 0)

## Limits

- A slot holds 512 bytes, so messages longer than 472 bytes are cut (`stored` < `len` in the record); a cut
  message is replayed cut.
- Connect messages other than plain opens (combine messages such as `stat()` or `access()` by path) are recorded
  but not replayed; the replay counts them as skipped.
- Replays are sequential, in recorded order, from one process. A crash that needs two requests at the same instant,
  hardware state, interrupts or timing may not come back; then Crash Encore says so and lists the last messages.
- The ring keeps the last 4096 messages. If a connection was opened before the oldest one, the replay opens the
  driver's path itself (`O_RDWR`).
- Pulses are not recorded. Only the x86_64 build has been run.
- Crash Encore measures only its own and the sample driver's behaviour (counts); it never times QNX itself.

## Layout

- `include/encore.h`: the record format and the recorder's two calls
- `lib/encore_rec.c`: the recorder
- `tools/encore_dump.c`, `tools/encore_replay.c`: target tools
- `sample/busdrv.c`, `sample/busdrv.h`, `sample/bench.c`: the sample driver and its bench traffic
- `sample/tests/`: tests written by Crash Encore
- `host/encore.py`: the host tool
- `host/console.py`: a browser terminal for the same commands, in large type (the video was filmed with it)
- `runs/`: reports and logs of our runs

## Licence

MIT, see `LICENSE`.
