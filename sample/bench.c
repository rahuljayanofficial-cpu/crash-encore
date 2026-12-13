/*
 * bench: bench traffic for the sample driver. Three clients send a random
 * mix of frames, status reads, channel selections, channel-count changes
 * and reopens, until the driver stops answering or the budget runs out.
 *
 * usage: bench [path] [seed] [budget]
 * exit:  3 when the driver went away, 0 when the budget ran out
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "busdrv.h"

#define CLIENTS 3

int main(int argc, char **argv)
{
    const char *path = argc > 1 ? argv[1] : BUSDRV_PATH;
    unsigned seed = argc > 2 ? (unsigned)strtoul(argv[2], NULL, 0) : 1;
    long budget = argc > 3 ? strtol(argv[3], NULL, 0) : 200000;
    int fd[CLIENTS], channels = 4;
    long ops = 0, sent[5] = { 0 };

    srand(seed);
    for (int c = 0; c < CLIENTS; c++)
        if ((fd[c] = open(path, O_RDWR)) == -1) {
            perror("bench: open");
            return 1;
        }

    while (ops < budget) {
        int c = rand() % CLIENTS, r = rand() % 1000, kind, failed;
        if (r < 600) {                       /* a frame */
            char frame[48];
            int n = 8 + rand() % 40;
            memset(frame, 'a' + c, (size_t)n);
            kind = 0;
            failed = write(fd[c], frame, (size_t)n) != n;
        } else if (r < 960) {                /* a status read */
            char line[80];
            kind = 1;
            failed = read(fd[c], line, sizeof line) < 0;
        } else if (r < 980) {                /* select a channel */
            int k = rand() % channels;
            kind = 2;
            failed = (errno = devctl(fd[c], DCMD_BUS_SELECT, &k, sizeof k, NULL)) != EOK;
        } else if (r < 995) {                /* change the channel count */
            int n = 2 + rand() % (BUSDRV_MAXCH - 1);
            kind = 3;
            failed = (errno = devctl(fd[c], DCMD_BUS_SET_CHANNELS, &n, sizeof n, NULL)) != EOK;
            if (!failed)
                channels = n;
        } else {                             /* the client reopens */
            kind = 4;
            close(fd[c]);
            failed = (fd[c] = open(path, O_RDWR)) == -1;
        }
        ops++;
        sent[kind]++;
        if (failed && access(path, F_OK) == -1) {
            printf("bench: driver went away after %ld client operations "
                   "(frames %ld, reads %ld, selects %ld, channel changes %ld, reopens %ld)\n",
                   ops, sent[0], sent[1], sent[2], sent[3], sent[4]);
            return 3;
        }
    }
    printf("bench: budget of %ld operations used, driver still answering\n", budget);
    return 0;
}
