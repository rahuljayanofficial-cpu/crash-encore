/*
 * encore_dump: saves the messages a driver recorded, oldest first, from its
 * shared-memory ring (still there after the driver crashed) to a file.
 *
 * usage: encore_dump <name> <out-file>      reads /dev/shmem/encore.<name>
 *        (use <name>.prev for the ring kept from the run before a restart)
 */
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include "encore.h"

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "usage: encore_dump <name> <out-file>\n");
        return 1;
    }
    char shm[96];
    snprintf(shm, sizeof shm, "/encore.%s", argv[1]);
    int fd = shm_open(shm, O_RDONLY, 0);
    struct stat sb;
    if (fd == -1 || fstat(fd, &sb) == -1 || (size_t)sb.st_size < ENCORE_HDR_SIZE) {
        fprintf(stderr, "encore_dump: no recording named %s\n", shm);
        return 1;
    }
    const uint8_t *p = mmap(NULL, (size_t)sb.st_size, PROT_READ, MAP_SHARED, fd, 0);
    close(fd);
    if (p == MAP_FAILED) {
        perror("encore_dump: mmap");
        return 1;
    }
    encore_ring_t head = *(const encore_ring_t *)p;
    if (memcmp(head.magic, ENCORE_MAGIC, 8) != 0 || head.slots == 0 ||
        ENCORE_HDR_SIZE + (size_t)head.slots * head.slot_size > (size_t)sb.st_size) {
        fprintf(stderr, "encore_dump: %s is not a Crash Encore ring\n", shm);
        return 1;
    }

    FILE *out = fopen(argv[2], "wb");
    if (!out) {
        perror("encore_dump: fopen");
        return 1;
    }
    uint8_t pad[ENCORE_HDR_SIZE] = { 0 };
    fwrite(pad, 1, sizeof pad, out);   /* header written last, with the count */

    uint64_t next = head.next, first = next > head.slots ? next - head.slots : 0;
    uint32_t saved = 0, lost = 0;
    for (uint64_t s = first; s < next; s++) {
        const encore_rec_t *r = (const encore_rec_t *)(p + ENCORE_HDR_SIZE +
                                                       (s % head.slots) * head.slot_size);
        if (r->seq != s + 1) {   /* overwritten, or cut off mid-copy by the crash */
            lost++;
            continue;
        }
        fwrite(r, head.slot_size, 1, out);
        saved++;
    }
    head.slots = saved;
    memcpy(pad, &head, sizeof head);
    fseek(out, 0, SEEK_SET);
    fwrite(pad, 1, sizeof pad, out);
    if (fclose(out) != 0) {
        perror("encore_dump: write");
        return 1;
    }
    printf("encore_dump: saved %u messages from %s (%llu recorded since the driver "
           "started, %u not usable), driver path %s\n",
           saved, shm, (unsigned long long)next, lost, head.mount);
    return 0;
}
