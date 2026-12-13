# Crash Encore: run seed2

| | |
|---|---|
| Driver | busdrv at /dev/sensbus |
| Crash | io_write() at busdrv.c:67, after 70 client operations of bench traffic |
| Messages kept through the crash | 74 of 74 recorded |
| Crash brought back | on replay 1, at the same line |
| Shortest replay | 3 of 74 messages (27 replay runs to find it) |
| Test written | sample/tests/encore_seed2.c |
| Test on busdrv | fails: the driver died at step 3 of 3 |
| Test on busdrv-fixed | passes |

## The shortest replay

1. devctl BUS_SELECT(3) on connection 1 (recorded message #63)
2. devctl BUS_SET_CHANNELS(3) on connection 2 (recorded message #70)
3. write 45 bytes on connection 2 (recorded message #74)
