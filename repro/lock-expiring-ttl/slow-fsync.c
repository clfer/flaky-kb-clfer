/* LD_PRELOAD shim: every fsync()/fdatasync() takes STALL_MS longer, like a disk that is slow to flush. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <unistd.h>

static void stall(void)
{
    const char *ms = getenv("STALL_MS");
    if (ms) usleep(atoi(ms) * 1000);
}
int fsync(int fd) { stall(); return ((int (*)(int)) dlsym(RTLD_NEXT, "fsync"))(fd); }
int fdatasync(int fd) { stall(); return ((int (*)(int)) dlsym(RTLD_NEXT, "fdatasync"))(fd); }
