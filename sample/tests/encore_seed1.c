/*
 * encore_seed1: written by Crash Encore from run "seed1".
 *
 * The driver at /dev/sensbus crashed in io_write() at busdrv.c:67. Of the 939 messages it
 * had recorded, these 4 still crash a fresh copy at that line.
 * Start the driver, then run this test:
 *   exit 0, "passes": the driver lived through every step;
 *   exit 1, "FAILS":  the driver died during the steps.
 */
#include <devctl.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/neutrino.h>
#include "busdrv.h"

#define TEST "encore_seed1"
#define DRIVER_PATH "/dev/sensbus"
#define STEPS 4

static int step;

static unsigned char d1[] = {
    0x08, 0x00, 0x00, 0x00
};
static unsigned char d2[] = {
    0x07, 0x00, 0x00, 0x00
};
static unsigned char d3[] = {
    0x07, 0x00, 0x00, 0x00
};
static unsigned char d4[] = {
    0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61,
    0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61, 0x61,
    0x61
};

/* Stop with FAILS once the driver is gone. A failed call gives it up to 2 s to go. */
static void check(int failed)
{
    for (int t = 0; t <= (failed ? 200 : 0); t++) {
        if (access(DRIVER_PATH, F_OK) == -1) {
            printf("%s: FAILS, the driver died at step %d of %d\n", TEST, step, STEPS);
            exit(1);
        }
        if (failed)
            usleep(10000);
    }
}

int main(void)
{
    int fd1 = -1, fd2 = -1;

    /* step 1 of 4 (recorded message #863): devctl BUS_SET_CHANNELS(8) */
    step = 1;
    fd1 = open(DRIVER_PATH, O_RDWR);   /* its open came before the recording */
    check(devctl(fd1, DCMD_BUS_SET_CHANNELS, d1, sizeof d1, NULL) != EOK);

    /* step 2 of 4 (recorded message #906): devctl BUS_SELECT(7) */
    step = 2;
    check(devctl(fd1, DCMD_BUS_SELECT, d2, sizeof d2, NULL) != EOK);

    /* step 3 of 4 (recorded message #937): devctl BUS_SET_CHANNELS(7) */
    step = 3;
    check(devctl(fd1, DCMD_BUS_SET_CHANNELS, d3, sizeof d3, NULL) != EOK);

    /* step 4 of 4 (recorded message #939): write 25 bytes */
    step = 4;
    fd2 = open(DRIVER_PATH, O_RDWR);   /* its open came before the recording */
    check(write(fd2, d4, sizeof d4) == -1);

    for (int t = 0; t < 100; t++) {   /* a crash just after the last step still counts */
        check(0);
        usleep(10000);
    }
    printf("%s: passes, the driver lived through all %d steps\n", TEST, STEPS);
    return 0;
}
