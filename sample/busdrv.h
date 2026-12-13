/* Commands of the sample sensor-bus driver, shared with its clients. */
#ifndef BUSDRV_H
#define BUSDRV_H

#include <devctl.h>

#define BUSDRV_PATH "/dev/sensbus"
#define BUSDRV_MAXCH 8

/* Set how many channels the bus has (1..BUSDRV_MAXCH). */
#define DCMD_BUS_SET_CHANNELS __DIOT(_DCMD_MISC, 0x41, int)
/* Select the channel that later writes go to (0..channels-1). */
#define DCMD_BUS_SELECT       __DIOT(_DCMD_MISC, 0x42, int)

#endif
