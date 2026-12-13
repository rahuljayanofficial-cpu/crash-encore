/*
 * Crash Encore recorder: linked into a resource manager, it keeps the last
 * ENCORE_SLOTS incoming messages in shared memory that outlives a crash.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <sys/stat.h>
#include "encore.h"

static encore_ring_t *ring;
static uint8_t *slots;

static size_t ring_bytes(void)
{
    return ENCORE_HDR_SIZE + (size_t)ENCORE_SLOTS * ENCORE_SLOT_SIZE;
}

/* Map a shared-memory object of the ring's size; create it if asked. */
static void *map_ring(const char *shm, int create)
{
    int fd = shm_open(shm, create ? O_RDWR | O_CREAT : O_RDWR, 0600);
    if (fd == -1)
        return NULL;
    struct stat sb;
    if (create ? ftruncate(fd, (off_t)ring_bytes()) == -1
               : fstat(fd, &sb) == -1 || (size_t)sb.st_size < ring_bytes()) {
        close(fd);
        return NULL;
    }
    void *p = mmap(NULL, ring_bytes(), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    return p == MAP_FAILED ? NULL : p;
}

int encore_rec_init(const char *name, const char *mount)
{
    char shm[96], prev[104];
    const char *env = getenv("ENCORE_NAME");

    if (getenv("ENCORE_OFF"))
        return 0;
    if (env && *env)
        name = env;
    snprintf(shm, sizeof shm, "/encore.%s", name);
    snprintf(prev, sizeof prev, "%s.prev", shm);

    /* Keep what an earlier run recorded: it may be the only record of a crash. */
    encore_ring_t *old = map_ring(shm, 0);
    if (old) {
        if (memcmp(old->magic, ENCORE_MAGIC, 8) == 0 && old->next > 0) {
            shm_unlink(prev);
            void *copy = map_ring(prev, 1);
            if (copy) {
                memcpy(copy, old, ring_bytes());
                munmap(copy, ring_bytes());
            }
        }
        munmap(old, ring_bytes());
    }

    shm_unlink(shm);
    void *p = map_ring(shm, 1);
    if (!p)
        return -1;
    memset(p, 0, ring_bytes());
    ring = p;
    slots = (uint8_t *)p + ENCORE_HDR_SIZE;
    ring->slots = ENCORE_SLOTS;
    ring->slot_size = ENCORE_SLOT_SIZE;
    snprintf(ring->mount, sizeof ring->mount, "%s", mount);
    snprintf(ring->name, sizeof ring->name, "%s", name);
    memcpy(ring->magic, ENCORE_MAGIC, 8);
    return 0;
}

void encore_record(dispatch_context_t *dctp)
{
    resmgr_context_t *ctp = &dctp->resmgr_context;

    if (!ring || ctp->rcvid <= 0)   /* pulses and receive errors are not requests */
        return;

    uint64_t s = __atomic_fetch_add(&ring->next, 1, __ATOMIC_RELAXED);
    encore_rec_t *r = (encore_rec_t *)(slots + (s % ENCORE_SLOTS) * ENCORE_SLOT_SIZE);
    __atomic_store_n(&r->seq, 0, __ATOMIC_RELAXED);

    const uint16_t *hdr = (const uint16_t *)ctp->msg;
    size_t have = (size_t)ctp->info.msglen;        /* bytes in our receive buffer */
    size_t want = (size_t)ctp->info.srcmsglen;     /* bytes the client sent */
    if (want < have)
        want = have;
    size_t keep = want < ENCORE_DATA_MAX ? want : ENCORE_DATA_MAX;
    size_t n = keep < have ? keep : have;

    r->pid = ctp->info.pid;
    r->coid = ctp->info.coid;
    r->scoid = ctp->info.scoid;
    r->type = hdr[0];
    r->subtype = hdr[1];
    r->len = (uint32_t)want;
    memcpy(r->data, ctp->msg, n);
    if (keep > n) {   /* the rest is still in the client's buffer: copy, never wait */
        ssize_t got = MsgRead(ctp->rcvid, r->data + n, keep - n, n);
        if (got > 0)
            n += (size_t)got;
    }
    r->stored = (uint32_t)n;
    __atomic_store_n(&r->seq, s + 1, __ATOMIC_RELEASE);
}
