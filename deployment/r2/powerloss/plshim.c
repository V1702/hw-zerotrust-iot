/* plshim.c -- emulated power loss for the R2 FU1 campaign (LD_PRELOAD).
 *
 * TIER: SW-MEASURED (emulated power loss). This is NOT a real power cut: it
 * models the strict POSIX durability contract, nothing weaker and nothing
 * stronger than it (no ext4 auto_da_alloc, no "rename is usually ordered").
 *
 * MODEL. A file's CONTENTS are durable as of its last completed fsync /
 * fdatasync (or each write on an O_SYNC / O_DSYNC descriptor). A directory's
 * ENTRIES (names -> inodes) are durable as of the last fsync (or fdatasync:
 * Linux commits a directory's entries for both) of that directory.
 * Everything else -- write, pwrite, writev, rename, unlink, ftruncate, a create,
 * sync_file_range (data only, no metadata, no guarantee) -- is VOLATILE until one
 * of those lands. At the crash the restore tool (plctl.py) rebuilds every
 * monitored root from the durable record only: a renamed file whose directory
 * was never fsynced comes back under its OLD name; a file whose data was never
 * fsynced comes back EMPTY.
 *
 * The durable record is CAPTURED at the moment the fsync returns (the file's
 * bytes are copied to PLSHIM_DIR/data/<dev>_<ino>; a directory's listing to
 * PLSHIM_DIR/dirs/). So the shim does not need to replay writes: a write that
 * is never followed by an fsync is lost by construction. Intercepting the
 * mutating calls is for CRASH POINTS: every one of them on a monitored path
 * bumps a counter shared by all processes (PLSHIM_DIR/ctl, MAP_SHARED); when it
 * reaches crash_at, the op is NOT performed, "crashed" is set and the process
 * SIGKILLs itself -- and so does any process that touches a monitored path
 * afterwards (the machine is off).
 *
 * NOT COVERED (reported by the campaign, never silently assumed): writes through
 * a MAP_SHARED writable mmap of a monitored file (logged as MMAP_WRITE, which
 * the campaign treats as a coverage failure); glibc-internal calls that bypass
 * the PLT (e.g. fwrite inside libcrypto) -- harmless for DURABILITY (an
 * un-intercepted write is volatile, which is the pessimistic side) but they are
 * not crash points; raw syscall(2).
 *
 * Installed for EVERY process in the gateway container via /etc/ld.so.preload.
 * PLSHIM_BYPASS=1 makes a process invisible to it (only plctl.py sets it).
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/uio.h>
#include <unistd.h>

struct ctl {
    _Atomic int64_t ops;       /* monitored mutating ops so far              */
    _Atomic int64_t crash_at;  /* 0 = disarmed; op number that never happens */
    _Atomic int32_t crashed;   /* the machine is off                          */
    _Atomic int32_t mmap_write;/* a writable shared mapping was seen          */
    _Atomic int64_t durable_events;
};

static struct ctl *C;
static char ROOTS[16][PATH_MAX];
static int NROOTS = -1;
static char SHADOW[PATH_MAX];
static int BYPASS;
static __thread int inside;

#define REAL(ret, name, ...) \
    static ret (*real_##name)(__VA_ARGS__); \
    if (!real_##name) real_##name = dlsym(RTLD_NEXT, #name)

static void raw_log(const char *s) {
    if (!SHADOW[0]) return;
    char p[PATH_MAX];
    snprintf(p, sizeof p, "%s/oplog", SHADOW);
    int fd = (int)syscall(SYS_openat, AT_FDCWD, p, O_WRONLY | O_APPEND | O_CREAT, 0644);
    if (fd >= 0) { syscall(SYS_write, fd, s, strlen(s)); syscall(SYS_close, fd); }
}

static void init(void) {
    if (NROOTS >= 0) return;
    NROOTS = 0;
    const char *b = getenv("PLSHIM_BYPASS");
    BYPASS = b && *b == '1';
    const char *d = getenv("PLSHIM_DIR");
    snprintf(SHADOW, sizeof SHADOW, "%s", d && *d ? d : "/plshadow");
    const char *r = getenv("PLSHIM_ROOTS");
    if (!r || !*r) r = "/pki:/broker-certs:/state";
    char buf[4096];
    snprintf(buf, sizeof buf, "%s", r);
    for (char *t = strtok(buf, ":"); t && NROOTS < 16; t = strtok(NULL, ":"))
        snprintf(ROOTS[NROOTS++], PATH_MAX, "%s", t);
    char p[PATH_MAX];
    snprintf(p, sizeof p, "%s/ctl", SHADOW);
    int fd = (int)syscall(SYS_openat, AT_FDCWD, p, O_RDWR);
    if (fd >= 0) {
        void *m = mmap(NULL, sizeof(struct ctl), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (m != MAP_FAILED) C = m;
        syscall(SYS_close, fd);
    }
}

static int under_root(const char *path) {
    if (!path || path[0] != '/') return 0;
    for (int i = 0; i < NROOTS; i++) {
        size_t n = strlen(ROOTS[i]);
        if (strncmp(path, ROOTS[i], n) == 0 && (path[n] == '/' || path[n] == 0)) return 1;
    }
    return 0;
}

static int fd_path(int fd, char *out) {
    char l[64];
    snprintf(l, sizeof l, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(l, out, PATH_MAX - 1);
    if (n < 0) return -1;
    out[n] = 0;
    return 0;
}

static void abs_at(int dirfd, const char *p, char *out) {
    if (!p) { out[0] = 0; return; }
    if (p[0] == '/') { snprintf(out, PATH_MAX, "%s", p); return; }
    char base[PATH_MAX];
    if (dirfd == AT_FDCWD) { if (!getcwd(base, sizeof base)) base[0] = 0; }
    else if (fd_path(dirfd, base) < 0) base[0] = 0;
    snprintf(out, PATH_MAX, "%s/%s", base, p);
}

static int active(void) { init(); return C && !BYPASS && !inside; }

static void die(void) { kill(getpid(), SIGKILL); for (;;) pause(); }

/* one monitored mutating op: count it; at crash_at (or after) the op never runs */
static void tick(const char *op, const char *path) {
    if (atomic_load(&C->crashed)) die();
    int64_t n = atomic_fetch_add(&C->ops, 1) + 1;
    int64_t at = atomic_load(&C->crash_at);
    char line[PATH_MAX + 96];
    snprintf(line, sizeof line, "%lld %d %s %s%s\n", (long long)n, getpid(), op, path,
             (at && n >= at) ? " CRASH" : "");
    raw_log(line);
    if (at && n >= at) { atomic_store(&C->crashed, 1); die(); }
}

/* ------------------------------------------------- durable-record capture */
static void copy_to(int src_fd, const char *dst) {
    char tmp[PATH_MAX];
    snprintf(tmp, sizeof tmp, "%s.tmp%d", dst, getpid());
    int out = (int)syscall(SYS_openat, AT_FDCWD, tmp, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (out < 0) return;
    /* the caller's descriptor may be write-only ("wb"): read through a fresh
       read-only open of the same inode */
    char self[64];
    snprintf(self, sizeof self, "/proc/self/fd/%d", src_fd);
    int in = (int)syscall(SYS_openat, AT_FDCWD, self, O_RDONLY | O_CLOEXEC);
    if (in < 0) { syscall(SYS_close, out); syscall(SYS_unlinkat, AT_FDCWD, tmp, 0); return; }
    char b[65536];
    off_t off = 0;
    ssize_t n;
    while ((n = pread(in, b, sizeof b, off)) > 0) {
        syscall(SYS_write, out, b, n);
        off += n;
    }
    syscall(SYS_close, in);
    syscall(SYS_close, out);
    syscall(SYS_renameat, AT_FDCWD, tmp, AT_FDCWD, dst);
}

static void enc(const char *path, char *out) {          /* /a/b -> %2Fa%2Fb */
    char *o = out;
    for (const char *p = path; *p && o - out < PATH_MAX - 4; p++) {
        if (*p == '/' || *p == '%') { sprintf(o, "%%%02X", (unsigned char)*p); o += 3; }
        else *o++ = *p;
    }
    *o = 0;
}

/* (dev, ino, birth time): an inode number is reused within milliseconds after
   a rename-over frees it, and a reused inode must NOT inherit the durable
   bytes of the file that had the number before */
static int key_at(int dirfd, const char *name, int flags, char *out, size_t n,
                  mode_t *mode) {
    struct statx sx;
    if (statx(dirfd, name, flags | AT_SYMLINK_NOFOLLOW, STATX_INO | STATX_BTIME | STATX_TYPE | STATX_MODE, &sx) < 0)
        return -1;
    long long bt = (sx.stx_mask & STATX_BTIME)
        ? (long long)sx.stx_btime.tv_sec * 1000000000LL + sx.stx_btime.tv_nsec
        : (long long)sx.stx_ctime.tv_sec * 1000000000LL + sx.stx_ctime.tv_nsec;
    snprintf(out, n, "%u.%u_%llu_%lld", sx.stx_dev_major, sx.stx_dev_minor,
             (unsigned long long)sx.stx_ino, bt);
    if (mode) *mode = sx.stx_mode;
    return 0;
}

static void capture_fd(int fd, const char *why) {
    char path[PATH_MAX];
    struct stat st;
    if (fd_path(fd, path) < 0 || !under_root(path) || fstat(fd, &st) < 0) return;
    char dst[PATH_MAX + 64], line[PATH_MAX + 64];
    char key[160];
    if (S_ISREG(st.st_mode)) {
        if (key_at(fd, "", AT_EMPTY_PATH, key, sizeof key, NULL) < 0) return;
        snprintf(dst, sizeof dst, "%s/data/%s", SHADOW, key);
        copy_to(fd, dst);
    } else if (S_ISDIR(st.st_mode)) {
        char e[PATH_MAX];
        enc(path, e);
        snprintf(dst, sizeof dst, "%s/dirs/%s", SHADOW, e);
        char tmp[PATH_MAX + 80];
        snprintf(tmp, sizeof tmp, "%s.tmp%d", dst, getpid());
        int out = (int)syscall(SYS_openat, AT_FDCWD, tmp, O_WRONLY | O_CREAT | O_TRUNC, 0600);
        DIR *dd = opendir(path);
        if (out >= 0 && dd) {
            struct dirent *de;
            while ((de = readdir(dd))) {
                if (!strcmp(de->d_name, ".") || !strcmp(de->d_name, "..")) continue;
                mode_t md;
                if (key_at(dirfd(dd), de->d_name, 0, key, sizeof key, &md) < 0) continue;
                int k = snprintf(line, sizeof line, "%s\t%s\t%o\n", de->d_name, key, md);
                syscall(SYS_write, out, line, k);
            }
        }
        if (dd) closedir(dd);
        if (out >= 0) { syscall(SYS_close, out); syscall(SYS_renameat, AT_FDCWD, tmp, AT_FDCWD, dst); }
    } else return;
    atomic_fetch_add(&C->durable_events, 1);
    snprintf(line, sizeof line, "- %d DURABLE(%s) %s\n", getpid(), why, path);
    raw_log(line);
}

static int fd_monitored(int fd, char *path) {
    return fd_path(fd, path) == 0 && under_root(path);
}

static int fd_is_sync(int fd) {
    int fl = fcntl(fd, F_GETFL);
    return fl >= 0 && (fl & (O_SYNC | O_DSYNC));
}

/* ------------------------------------------------------------ interposers */
#define FD_OP(opname, fd)                                    \
    char _p[PATH_MAX];                                        \
    int _mon = active() && fd_monitored(fd, _p);              \
    if (_mon) tick(opname, _p);

#define AFTER_WRITE(fd, r)                                    \
    if (_mon && (r) >= 0 && fd_is_sync(fd)) { inside = 1; capture_fd(fd, "O_SYNC"); inside = 0; }

ssize_t write(int fd, const void *b, size_t n) {
    REAL(ssize_t, write, int, const void *, size_t);
    FD_OP("write", fd);
    ssize_t r = real_write(fd, b, n);
    AFTER_WRITE(fd, r);
    return r;
}

ssize_t pwrite(int fd, const void *b, size_t n, off_t o) {
    REAL(ssize_t, pwrite, int, const void *, size_t, off_t);
    FD_OP("pwrite", fd);
    ssize_t r = real_pwrite(fd, b, n, o);
    AFTER_WRITE(fd, r);
    return r;
}

ssize_t pwrite64(int fd, const void *b, size_t n, off64_t o) {
    REAL(ssize_t, pwrite64, int, const void *, size_t, off64_t);
    FD_OP("pwrite64", fd);
    ssize_t r = real_pwrite64(fd, b, n, o);
    AFTER_WRITE(fd, r);
    return r;
}

ssize_t writev(int fd, const struct iovec *v, int c) {
    REAL(ssize_t, writev, int, const struct iovec *, int);
    FD_OP("writev", fd);
    ssize_t r = real_writev(fd, v, c);
    AFTER_WRITE(fd, r);
    return r;
}

ssize_t pwritev(int fd, const struct iovec *v, int c, off_t o) {
    REAL(ssize_t, pwritev, int, const struct iovec *, int, off_t);
    FD_OP("pwritev", fd);
    ssize_t r = real_pwritev(fd, v, c, o);
    AFTER_WRITE(fd, r);
    return r;
}

int ftruncate(int fd, off_t len) {
    REAL(int, ftruncate, int, off_t);
    FD_OP("ftruncate", fd);
    return real_ftruncate(fd, len);
}

int ftruncate64(int fd, off64_t len) {
    REAL(int, ftruncate64, int, off64_t);
    FD_OP("ftruncate64", fd);
    return real_ftruncate64(fd, len);
}

int fsync(int fd) {
    REAL(int, fsync, int);
    FD_OP("fsync", fd);
    int r = real_fsync(fd);
    if (_mon && r == 0) { inside = 1; capture_fd(fd, "fsync"); inside = 0; }
    return r;
}

int fdatasync(int fd) {
    REAL(int, fdatasync, int);
    FD_OP("fdatasync", fd);
    int r = real_fdatasync(fd);
    /* data + the size needed to read it back: a regular file's CONTENT.
       On a DIRECTORY fd, Linux (ext4/xfs/btrfs) commits the entries exactly as
       fsync does, and SQLite (HAVE_FDATASYNC build: it imports fdatasync, never
       fsync) syncs its journal's directory ONLY this way. Step 3a: treating it as
       a no-op modelled states a real disk cannot reach. PLSHIM_LEGACY_DIR_FDATASYNC=1
       restores the old no-op (mutation control for validate_shim.py). */
    if (_mon && r == 0) {
        struct stat st;
        static int legacy = -1;
        if (legacy < 0) { const char *e = getenv("PLSHIM_LEGACY_DIR_FDATASYNC"); legacy = e && *e == '1'; }
        if (fstat(fd, &st) == 0 && (S_ISREG(st.st_mode) || (S_ISDIR(st.st_mode) && !legacy))) {
            inside = 1; capture_fd(fd, "fdatasync"); inside = 0;
        }
    }
    return r;
}

int sync_file_range(int fd, off64_t o, off64_t n, unsigned int fl) {
    REAL(int, sync_file_range, int, off64_t, off64_t, unsigned int);
    FD_OP("sync_file_range", fd);          /* counted; NEVER makes anything durable */
    return real_sync_file_range(fd, o, n, fl);
}

void sync(void) {
    REAL(void, sync, void);
    if (active()) { tick("sync", "*"); raw_log("- SYNC_UNSUPPORTED\n"); }
    real_sync();
}

int syncfs(int fd) {
    REAL(int, syncfs, int);
    FD_OP("syncfs", fd);
    if (_mon) raw_log("- SYNCFS_UNSUPPORTED\n");
    return real_syncfs(fd);
}

static void path_op(const char *op, int dirfd, const char *p) {
    if (!active()) return;
    char a[PATH_MAX];
    abs_at(dirfd, p, a);
    if (under_root(a)) tick(op, a);
}

int rename(const char *a, const char *b) {
    REAL(int, rename, const char *, const char *);
    path_op("rename", AT_FDCWD, b);
    return real_rename(a, b);
}

int renameat(int d1, const char *a, int d2, const char *b) {
    REAL(int, renameat, int, const char *, int, const char *);
    path_op("renameat", d2, b);
    return real_renameat(d1, a, d2, b);
}

int renameat2(int d1, const char *a, int d2, const char *b, unsigned int f) {
    REAL(int, renameat2, int, const char *, int, const char *, unsigned int);
    path_op("renameat2", d2, b);
    return real_renameat2(d1, a, d2, b, f);
}

int unlink(const char *p) {
    REAL(int, unlink, const char *);
    path_op("unlink", AT_FDCWD, p);
    return real_unlink(p);
}

int unlinkat(int d, const char *p, int f) {
    REAL(int, unlinkat, int, const char *, int);
    path_op("unlinkat", d, p);
    return real_unlinkat(d, p, f);
}

int truncate(const char *p, off_t len) {
    REAL(int, truncate, const char *, off_t);
    path_op("truncate", AT_FDCWD, p);
    return real_truncate(p, len);
}

int mkdir(const char *p, mode_t m) {
    REAL(int, mkdir, const char *, mode_t);
    path_op("mkdir", AT_FDCWD, p);
    return real_mkdir(p, m);
}

static int open_common(const char *opname, int dirfd, const char *p, int flags) {
    if (!active()) return 0;
    char a[PATH_MAX];
    abs_at(dirfd, p, a);
    if (!under_root(a)) return 0;
    if (flags & (O_CREAT | O_TRUNC)) tick(opname, a);
    if (flags & (O_SYNC | O_DSYNC)) {
        char l[PATH_MAX + 32];
        snprintf(l, sizeof l, "- %d OSYNC_OPEN %s\n", getpid(), a);
        raw_log(l);
    }
    return 1;
}

int open(const char *p, int flags, ...) {
    REAL(int, open, const char *, int, ...);
    mode_t m = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list ap; va_start(ap, flags); m = va_arg(ap, int); va_end(ap); }
    open_common("open", AT_FDCWD, p, flags);
    return real_open(p, flags, m);
}

int open64(const char *p, int flags, ...) {
    REAL(int, open64, const char *, int, ...);
    mode_t m = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list ap; va_start(ap, flags); m = va_arg(ap, int); va_end(ap); }
    open_common("open", AT_FDCWD, p, flags);
    return real_open64(p, flags, m);
}

int openat(int d, const char *p, int flags, ...) {
    REAL(int, openat, int, const char *, int, ...);
    mode_t m = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list ap; va_start(ap, flags); m = va_arg(ap, int); va_end(ap); }
    open_common("openat", d, p, flags);
    return real_openat(d, p, flags, m);
}

int openat64(int d, const char *p, int flags, ...) {
    REAL(int, openat64, int, const char *, int, ...);
    mode_t m = 0;
    if (flags & (O_CREAT | O_TMPFILE)) { va_list ap; va_start(ap, flags); m = va_arg(ap, int); va_end(ap); }
    open_common("openat", d, p, flags);
    return real_openat64(d, p, flags, m);
}

ssize_t copy_file_range(int i, off64_t *oi, int o, off64_t *oo, size_t n, unsigned int f) {
    REAL(ssize_t, copy_file_range, int, off64_t *, int, off64_t *, size_t, unsigned int);
    FD_OP("copy_file_range", o);
    return real_copy_file_range(i, oi, o, oo, n, f);
}

ssize_t sendfile(int o, int i, off_t *off, size_t n) {
    REAL(ssize_t, sendfile, int, int, off_t *, size_t);
    FD_OP("sendfile", o);
    return real_sendfile(o, i, off, n);
}

static void check_map(int prot, int flags, int fd) {
    char p[PATH_MAX];
    if (fd >= 0 && (prot & PROT_WRITE) && (flags & MAP_SHARED) && active() && fd_monitored(fd, p)) {
        atomic_store(&C->mmap_write, 1);
        char l[PATH_MAX + 32];
        snprintf(l, sizeof l, "- %d MMAP_WRITE %s\n", getpid(), p);
        raw_log(l);
    }
}

void *mmap(void *a, size_t n, int prot, int flags, int fd, off_t o) {
    REAL(void *, mmap, void *, size_t, int, int, int, off_t);
    check_map(prot, flags, fd);
    return real_mmap(a, n, prot, flags, fd, o);
}

void *mmap64(void *a, size_t n, int prot, int flags, int fd, off64_t o) {
    REAL(void *, mmap64, void *, size_t, int, int, int, off64_t);
    check_map(prot, flags, fd);
    return real_mmap64(a, n, prot, flags, fd, o);
}

/* ---------------------------------------------- plctl.py entry point (ctypes) */
/* Record PATH (a regular file or a directory) as durable NOW: the baseline
   snapshot, i.e. "the machine was cleanly synced when the campaign started". */
int plshim_capture_path(const char *path) {
    init();
    if (!C) return -2;
    int fd = (int)syscall(SYS_openat, AT_FDCWD, path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    inside = 1;
    capture_fd(fd, "baseline");
    inside = 0;
    syscall(SYS_close, fd);
    return 0;
}
