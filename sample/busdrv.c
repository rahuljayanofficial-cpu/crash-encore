/*
 * busdrv: a small sensor-bus resource manager, the sample driver for
 * Crash Encore. Clients write frames to the selected channel, read a status
 * line, and use devctl to set the number of channels or select one.
 *
 * It carries a real bug on purpose (built without -DFIXED): shrinking the
 * channel table frees the channels above the new count but leaves the
 * selected channel as it was. Only this order of requests, possibly from
 * different clients, crashes it:
 *     SELECT k  ...  SET_CHANNELS n (n <= k)  ...  WRITE
 * Built with -DFIXED, the selection is reset when it falls off the table.
 *
 * usage: busdrv [path]      (default /dev/sensbus)
 */
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include "busdrv.h"
#include "encore.h"

#define CHBUF 256

struct chan {
    size_t len;
    unsigned char buf[CHBUF];
};

static struct chan *chans[BUSDRV_MAXCH];
static int nchan, cur;
static unsigned long frames;

static int set_channels(int n)
{
    if (n < 1 || n > BUSDRV_MAXCH)
        return EINVAL;
    for (int i = n; i < BUSDRV_MAXCH; i++) {
        free(chans[i]);
        chans[i] = NULL;
    }
    for (int i = 0; i < n; i++)
        if (!chans[i] && !(chans[i] = calloc(1, sizeof *chans[i])))
            return ENOMEM;
    nchan = n;
#ifdef FIXED
    if (cur >= nchan)
        cur = 0;
#endif
    return EOK;
}

static int io_write(resmgr_context_t *ctp, io_write_t *msg, RESMGR_OCB_T *ocb)
{
    int status = iofunc_write_verify(ctp, msg, ocb, NULL);
    if (status != EOK)
        return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE)
        return ENOSYS;

    size_t n = (size_t)_IO_WRITE_GET_NBYTES(msg);
    if (n > CHBUF)
        n = CHBUF;
    struct chan *c = chans[cur];
    if (c->len + n > CHBUF)   /* the frame does not fit: the channel starts over */
        c->len = 0;
    if (resmgr_msgget(ctp, c->buf + c->len, n, sizeof msg->i) == -1)
        return errno;
    c->len += n;
    frames++;
    _IO_SET_WRITE_NBYTES(ctp, n);
    return EOK;
}

static int io_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb)
{
    int status = iofunc_read_verify(ctp, msg, ocb, NULL);
    if (status != EOK)
        return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE)
        return ENOSYS;

    char text[80];
    size_t n = (size_t)snprintf(text, sizeof text, "channels=%d selected=%d frames=%lu\n",
                                nchan, cur, frames);
    size_t max = (size_t)_IO_READ_GET_NBYTES(msg);
    if (n > max)
        n = max;
    MsgReply(ctp->rcvid, (long)n, text, n);   /* a status line on every read */
    return _RESMGR_NOREPLY;
}

static int io_devctl(resmgr_context_t *ctp, io_devctl_t *msg, RESMGR_OCB_T *ocb)
{
    int status = iofunc_devctl_default(ctp, msg, ocb);
    if (status != _RESMGR_DEFAULT)
        return status;

    int arg = *(int *)_DEVCTL_DATA(msg->i);
    switch (msg->i.dcmd) {
    case DCMD_BUS_SET_CHANNELS:
        status = set_channels(arg);
        break;
    case DCMD_BUS_SELECT:
        if (arg < 0 || arg >= nchan)
            return EINVAL;
        cur = arg;
        status = EOK;
        break;
    default:
        return ENOSYS;
    }
    if (status != EOK)
        return status;
    memset(&msg->o, 0, sizeof msg->o);
    return _RESMGR_PTR(ctp, &msg->o, sizeof msg->o);
}

int main(int argc, char **argv)
{
    const char *path = argc > 1 ? argv[1] : BUSDRV_PATH;
    static resmgr_connect_funcs_t connect_funcs;
    static resmgr_io_funcs_t io_funcs;
    static iofunc_attr_t attr;
    resmgr_attr_t rattr = { .nparts_max = 1, .msg_max_size = 2048 };

    dispatch_t *dpp = dispatch_create();
    if (!dpp) {
        perror("busdrv: dispatch_create");
        return 1;
    }
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &connect_funcs, _RESMGR_IO_NFUNCS, &io_funcs);
    io_funcs.read = io_read;
    io_funcs.write = io_write;
    io_funcs.devctl = io_devctl;
    iofunc_attr_init(&attr, S_IFCHR | 0666, NULL, NULL);
    if (set_channels(4) != EOK)
        return 1;
    if (resmgr_attach(dpp, &rattr, path, _FTYPE_ANY, 0, &connect_funcs, &io_funcs, &attr) == -1) {
        perror("busdrv: resmgr_attach");
        return 1;
    }
    if (encore_rec_init("busdrv", path) == -1)   /* the driver runs on without it */
        perror("busdrv: encore_rec_init");

    dispatch_context_t *ctp = dispatch_context_alloc(dpp);
    for (;;) {
        if (!(ctp = dispatch_block(ctp))) {
            perror("busdrv: dispatch_block");
            return 1;
        }
        encore_record(ctp);
        dispatch_handler(ctp);
    }
}
