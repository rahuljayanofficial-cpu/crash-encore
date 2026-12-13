# Crash Encore: run seed1

| | |
|---|---|
| Driver | busdrv at /dev/sensbus |
| Crash | io_write() at busdrv.c:67, after 934 client operations of bench traffic |
| Messages kept through the crash | 939 of 939 recorded |
| Crash brought back | on replay 1, at the same line |
| Shortest replay | 4 of 939 messages (56 replay runs to find it) |
| Test written | sample/tests/encore_seed1.c |
| Test on busdrv | fails: the driver died at step 4 of 4 |
| Test on busdrv-fixed | passes |

## The shortest replay

1. devctl BUS_SET_CHANNELS(8) on connection 1 (recorded message #863)
2. devctl BUS_SELECT(7) on connection 1 (recorded message #906)
3. devctl BUS_SET_CHANNELS(7) on connection 1 (recorded message #937)
4. write 25 bytes on connection 2 (recorded message #939)
