/*
 * encore_replay: starts a fresh copy of a driver and sends it the saved
 * messages again, in their recorded order, until the driver dies or the
 * messages run out.
 *
 * Opens are replayed with open() on the driver's path, closes with close(),
 * and every other message is sent byte for byte with MsgSend() on the
 * connection that stands in for the client's original one.
 *
 * usage: encore_replay <saved-file> [-k keep-file] -- <driver> [args...]
 *   -k  replay only the messages whose numbers (1-based, in file order)
 *       are listed in keep-file, one per line
 * exit:  0 the driver died during the replay, 2 it survived, 1 error
 */
#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/iomsg.h>
#include <sys/neutrino.h>
#include <sys/wait.h>
#include "encore.h"

#define MAXCONN 256

struct conn { int32_t pid, coid; int fd; };
static struct conn conns[MAXCONN];
static int nconns;

static int *conn_fd(int32_t pid, int32_t coid)
{
    for (int i = 0; i < nconns; i++)
        if (conns[i].pid == pid && conns[i].coid == coid)
            return &conns[i].fd;
    if (nconns == MAXCONN)
        return NULL;
    conns[nconns] = (struct conn){ pid, coid, -1 };
    return &conns[nconns++].fd;
}

static void nap_ms(long ms)
{
    struct timespec ts = { ms / 1000, (ms % 1000) * 1000000L };
    nanosleep(&ts, NULL);
}

/* Has the driver ended? Waits up to ms for it; fills *status if so. */
static int ended(pid_t child, int *status, long ms)
{
    for (long t = 0;; t += 10) {
        if (waitpid(child, status, WNOHANG) == child)
            return 1;
        if (t >= ms)
            return 0;
        nap_ms(10);
    }
}

int main(int argc, char **argv)
{
    const char *keepfile = NULL;
    int a = 2;
    if (argc < 4) {
        fprintf(stderr, "usage: encore_replay <saved-file> [-k keep-file] -- <driver> [args...]\n");
        return 1;
    }
    if (a + 1 < argc && strcmp(argv[a], "-k") == 0) {
        keepfile = argv[a + 1];
        a += 2;
    }
    if (a >= argc || strcmp(argv[a], "--") != 0 || a + 1 >= argc) {
        fprintf(stderr, "encore_replay: expected -- <driver> [args...]\n");
        return 1;
    }
    char **drv = argv + a + 1;

    /* Load the saved messages. */
    FILE *in = fopen(argv[1], "rb");
    static uint8_t hbuf[ENCORE_HDR_SIZE];
    if (!in || fread(hbuf, 1, sizeof hbuf, in) != sizeof hbuf) {
        fprintf(stderr, "encore_replay: cannot read %s\n", argv[1]);
        return 1;
    }
    encore_ring_t head;
    memcpy(&head, hbuf, sizeof head);
    if (memcmp(head.magic, ENCORE_MAGIC, 8) != 0 || head.slot_size < sizeof(encore_rec_t)) {
        fprintf(stderr, "encore_replay: %s is not a Crash Encore file\n", argv[1]);
        return 1;
    }
    uint8_t *recs = malloc((size_t)head.slots * head.slot_size + 1);
    char *keep = calloc(head.slots + 1, 1);
    if (!recs || !keep || fread(recs, head.slot_size, head.slots, in) != head.slots) {
        fprintf(stderr, "encore_replay: %s is cut short\n", argv[1]);
        return 1;
    }
    fclose(in);
    uint32_t chosen = head.slots;
    if (keepfile) {
        FILE *k = fopen(keepfile, "r");
        unsigned long i;
        if (!k) {
            perror("encore_replay: keep-file");
            return 1;
        }
        chosen = 0;
        while (fscanf(k, "%lu", &i) == 1)
            if (i >= 1 && i <= head.slots && !keep[i])
                keep[i] = 1, chosen++;
        fclose(k);
    } else {
        memset(keep, 1, head.slots + 1);
    }

    /* A fresh copy of the driver, recording into its own ring. */
    if (access(head.mount, F_OK) == 0) {
        fprintf(stderr, "encore_replay: %s is still served by another process; stop it first\n",
                head.mount);
        return 1;
    }
    pid_t child = fork();
    if (child == 0) {
        setenv("ENCORE_NAME", "replay", 1);
        execv(drv[0], drv);
        _exit(127);
    }
    int status = 0;
    for (int t = 0; access(head.mount, F_OK) == -1; t += 10) {
        if (child == -1 || t > 5000 || ended(child, &status, 0)) {
            fprintf(stderr, "encore_replay: the driver did not come up at %s\n", head.mount);
            return 1;
        }
        nap_ms(10);
    }

    uint32_t sent = 0, implicit = 0, skipped = 0;
    static uint8_t reply[4096];
    for (uint32_t i = 1; i <= head.slots; i++) {
        if (!keep[i])
            continue;
        const encore_rec_t *r = (const encore_rec_t *)(recs + (size_t)(i - 1) * head.slot_size);
        int *fd = conn_fd(r->pid, r->coid);
        int gone = 0;   /* a hint that the driver died; waitpid() has the last word */
        if (!fd) {
            skipped++;
            continue;
        }
        if (r->type == _IO_CONNECT) {
            const struct _io_connect *c = (const struct _io_connect *)r->data;
            if (r->subtype != _IO_CONNECT_OPEN || r->stored <= offsetof(struct _io_connect, path)) {
                skipped++;   /* combine messages (stat by path, ...) are not replayed yet */
                continue;
            }
            char path[256];
            const char *rel = c->path;
            snprintf(path, sizeof path, "%s%s%s", head.mount, *rel ? "/" : "", rel);
            int acc = (int)(c->ioflag & O_ACCMODE);   /* ioflag holds O_ACCMODE + 1 */
            int oflag = (acc ? acc - 1 : O_RDONLY) | (int)(c->ioflag & (O_APPEND | O_NONBLOCK));
            if (*fd != -1)
                close(*fd);
            *fd = open(path, oflag);
            gone = *fd == -1;
        } else {
            if (*fd == -1) {   /* its open was before the ring's oldest message */
                *fd = open(head.mount, O_RDWR);
                gone = *fd == -1;
                implicit++;
            }
            if (r->type == _IO_CLOSE) {
                close(*fd);
                *fd = -1;
            } else {
                /* an error reply (EINVAL, ...) is normal; ESRCH/EBADF mean the driver is gone */
                if (MsgSend(*fd, r->data, r->stored, reply, sizeof reply) == -1 &&
                    (errno == ESRCH || errno == EBADF))
                    gone = 1;
            }
        }
        sent++;
        /* the driver is our child: waitpid() sees its death without sending it anything */
        if (ended(child, &status, gone ? 2000 : 0)) {
            printf("encore_replay: the driver died at replayed message %u of %u "
                   "(file message %u, recorded #%llu, type 0x%x), ",
                   sent, chosen, i, (unsigned long long)r->seq, r->type);
            if (WIFSIGNALED(status))
                printf("ended by signal %d (%s)\n", WTERMSIG(status), strsignal(WTERMSIG(status)));
            else
                printf("exited with status %d\n", WEXITSTATUS(status));
            printf("encore_replay: messages sent %u, opened implicitly %u, skipped %u\n",
                   sent, implicit, skipped);
            return 0;
        }
    }
    if (ended(child, &status, 1000)) {
        printf("encore_replay: the driver died after all %u messages\n", sent);
        return 0;
    }
    printf("encore_replay: the driver survived all %u replayed messages; the crash did not "
           "come back (opened implicitly %u, skipped %u)\n", sent, implicit, skipped);
    kill(child, SIGTERM);
    ended(child, &status, 2000);
    return 2;
}
