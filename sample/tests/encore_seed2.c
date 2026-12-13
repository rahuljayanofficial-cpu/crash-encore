/*
 * encore_seed2: written by Crash Encore from run "seed2".
 *
 * The driver at /dev/sensbus crashed in io_write() at busdrv.c:67. Of the 74 messages it
 * had recorded, these 3 still crash a fresh copy at that line.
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

#define TEST "encore_seed2"
#define DRIVER_PATH "/dev/sensbus"
#define STEPS 3

static int step;

static unsigned char d1[] = {
    0x03, 0x00, 0x00, 0x00
};
static unsigned char d2[] = {
    0x03, 0x00, 0x00, 0x00
};
static unsigned char d3[] = {
    0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63,
    0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63,
    0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63,
    0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63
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

    /* step 1 of 3 (recorded message #63): devctl BUS_SELECT(3) */
    step = 1;
    fd1 = open(DRIVER_PATH, O_RDWR);   /* its open came before the recording */
    check(devctl(fd1, DCMD_BUS_SELECT, d1, sizeof d1, NULL) != EOK);

    /* step 2 of 3 (recorded message #70): devctl BUS_SET_CHANNELS(3) */
    step = 2;
    fd2 = open(DRIVER_PATH, O_RDWR);   /* its open came before the recording */
    check(devctl(fd2, DCMD_BUS_SET_CHANNELS, d2, sizeof d2, NULL) != EOK);

    /* step 3 of 3 (recorded message #74): write 45 bytes */
    step = 3;
    check(write(fd2, d3, sizeof d3) == -1);

    for (int t = 0; t < 100; t++) {   /* a crash just after the last step still counts */
        check(0);
        usleep(10000);
    }
    printf("%s: passes, the driver lived through all %d steps\n", TEST, STEPS);
    return 0;
}
