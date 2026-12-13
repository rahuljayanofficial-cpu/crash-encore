# Crash Encore

Turns a QNX 8.0 driver crash seen once into a replay that crashes it again, every time.

A small library (`lib/encore_rec.c`) linked into a resource manager keeps the driver's last
4096 incoming messages in a shared-memory ring (`/dev/shmem/encore.<name>`) that outlives a crash.
After a crash, `encore_dump` saves the ring, and `encore_replay` starts a fresh copy of the driver
and sends it the same messages again (opens with `open()`, closes with `close()`, everything else
byte for byte with `MsgSend()`), until it dies. The host tool reads the crash line from both core
files with the SDP's gdb and compares them.

Status: milestone 1 (record, crash, replay, same-line match). Shrinking the replay to the
fewest messages and writing it as a test come next.

## Layout
- `include/encore.h`: the record format and the recorder's two calls
- `lib/encore_rec.c`: the recorder (`encore_rec_init()`, `encore_record()`)
- `sample/busdrv.c`: a sample sensor-bus resource manager with a sequence-dependent bug
- `sample/bench.c`: bench traffic from three clients
- `tools/encore_dump.c`, `tools/encore_replay.c`: target tools
- `host/encore.py`: build, deploy, crash, replay, show
- `runs/m1/encore.log`: the milestone 1 run

## Build and run (QNX SDP 8.0, qcc 12.2.0, x86_64 QEMU target)
    set ENCORE_SDP_ENV=<path to qnxsdp-env.bat>     (or have qcc on PATH)
    python host/encore.py build
    ENCORE_PORT=<ssh port> ENCORE_KEY=<key> python host/encore.py demo m1 --seed 1
