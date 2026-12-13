/*
 * Crash Encore: the record format shared by the recorder (linked into a
 * resource manager), encore_dump and encore_replay.
 *
 * The recorder keeps the driver's most recent incoming messages in a
 * shared-memory object, /dev/shmem/encore.<name>. The object is not owned
 * by the driver process, so it is still there after the driver crashes.
 *
 * Layout (shared memory and saved files alike):
 *   encore_ring_t header, padded to ENCORE_HDR_SIZE bytes
 *   slots x slot_size bytes, each one encore_rec_t + raw message bytes
 * In shared memory the slots form a ring indexed by (seq - 1) % slots.
 * In a saved file they are in order, oldest first, and `slots` is the count.
 */
#ifndef ENCORE_H
#define ENCORE_H

#include <stdint.h>
#include <sys/dispatch.h>

#define ENCORE_MAGIC     "ENCORE1"
#define ENCORE_HDR_SIZE  256u
#define ENCORE_SLOTS     4096u   /* how many recent messages are kept */
#define ENCORE_SLOT_SIZE 512u    /* bytes per slot, record header included */

typedef struct {
    uint64_t seq;      /* 1-based message number; 0 while being written */
    int32_t  pid;      /* client process id */
    int32_t  coid;     /* client connection id (the client's fd) */
    int32_t  scoid;    /* server connection id */
    uint16_t type;     /* _IO_* message type */
    uint16_t subtype;  /* _IO_CONNECT_* subtype for connect messages */
    uint32_t len;      /* full length of the client's message */
    uint32_t stored;   /* bytes kept in data[]; less than len if cut */
    uint32_t pad;
    uint8_t  data[];   /* the raw message, as the client sent it */
} encore_rec_t;

#define ENCORE_DATA_MAX (ENCORE_SLOT_SIZE - (uint32_t)sizeof(encore_rec_t))

typedef struct {
    char     magic[8];
    uint32_t slots;      /* ring: capacity; saved file: records in file */
    uint32_t slot_size;
    uint64_t next;       /* messages recorded since the driver started */
    char     mount[128]; /* the path the driver attached */
    char     name[64];   /* recorder name */
} encore_ring_t;

/*
 * Call once, after resmgr_attach(). `name` picks /dev/shmem/encore.<name>;
 * the environment variable ENCORE_NAME overrides it and ENCORE_OFF turns
 * recording off. A ring left by an earlier run that still holds messages
 * is first copied to encore.<name>.prev, so a restart (for example by SLM)
 * does not wipe the record of a crash. Returns 0, or -1 with errno set.
 */
int encore_rec_init(const char *name, const char *mount);

/*
 * Call for every received message, after dispatch_block() and before
 * dispatch_handler(). It copies the message into the ring and returns;
 * it never waits, so the driver's own replies are never held up.
 */
void encore_record(dispatch_context_t *ctp);

#endif
