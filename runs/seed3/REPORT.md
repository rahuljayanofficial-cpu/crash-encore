# Crash Encore: run seed3

| | |
|---|---|
| Driver | busdrv at /dev/sensbus |
| Crash | io_write() at busdrv.c:67, after 231 client operations of bench traffic |
| Messages kept through the crash | 237 of 237 recorded |
| Crash brought back | on replay 1, at the same line |
| Shortest replay | 4 of 237 messages (34 replay runs to find it) |
| Test written | sample/tests/encore_seed3.c |
| Test on busdrv | fails: the driver died at step 4 of 4 |
| Test on busdrv-fixed | passes |

## The shortest replay

1. devctl BUS_SET_CHANNELS(6) on connection 1 (recorded message #186)
2. devctl BUS_SELECT(5) on connection 2 (recorded message #234)
3. devctl BUS_SET_CHANNELS(4) on connection 3 (recorded message #236)
4. write 47 bytes on connection 1 (recorded message #237)
