# Crash Encore: counted runs

Each seed drives the sample driver (busdrv) with bench traffic from three clients until it crashes; Crash Encore then brings the crash back from the recorded messages, shrinks the replay and writes it as a test. All numbers are counts from these runs.

| Seed | Client operations before the crash | Messages kept | Replays to bring it back | Replay length before -> after | Replay runs while shrinking | Test on busdrv | Test on busdrv-fixed |
|---|---|---|---|---|---|---|---|
| 1 | 934 | 939 of 939 | 1 | 939 -> 4 | 56 | fails: the driver died at step 4 of 4 | passes |
| 2 | 70 | 74 of 74 | 1 | 74 -> 3 | 27 | fails: the driver died at step 3 of 3 | passes |
| 3 | 231 | 237 of 237 | 1 | 237 -> 4 | 34 | fails: the driver died at step 4 of 4 | passes |

Crash line in every run, from the core files: io_write() at busdrv.c:67

When the crash does not come back: seed 1's messages replayed into busdrv-fixed 3 times; the driver lived through them every time, so Crash Encore said so and handed over the last messages (runs/seed1/last-messages.txt).

