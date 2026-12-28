/*
 * RSCode's Termux shim.
 *
 * The Android app cannot execute the programs Coiman needs (git, cargo, python, …): they live in
 * Termux, a different app. This shim is bundled as a native library, executes as the Coiman app,
 * and makes one Termux invocation look exactly like a local process:
 *
 *   - it creates a scratch directory in the shared folder both apps can see
 *     (/sdcard/Documents/RSCodeTermux) with a request directory in the app's own files folder;
 *   - the Activity's TermuxBroker sees the request and starts Termux's official RUN_COMMAND
 *     service with the generated `run.sh`;
 *   - this process copies its own stdin into the shared `in` file and tails the shared `out` and
 *     `err` files, so a parent using Command::output()/spawn() sees a normal, streaming child
 *     process;
 *   - when the remote command ends, the shim exits with its status.
 *
 * Shared storage is the only place both apps can write, and Android's shared storage has no named
 * pipes (mkfifo is refused). The stdin bridge is therefore a regular file: the shim appends the
 * bytes it receives to <scratch>/in, and the generated script feeds that file into a FIFO it
 * creates inside Termux's own home directory (a normal filesystem, where pipes work). The script
 * ends the feed when the shim writes <scratch>/in.done, so the remote command sees end-of-file on
 * stdin exactly as it would locally.
 *
 * The file is compiled twice by prepare.sh: libcoiman_termux_shim.so (tools) and
 * libcoiman_termux_shell.so (interactive terminal). The same binary serves both; the tool name is
 * in RSCODE_TERMUX_TOOL and "__terminal__" selects the `script`-wrapped interactive shell.
 *
 * Built-in Android backend: when the first-run setup stores "android" (linux-backend.conf), no
 * Linux environment is used at all. The terminal is Android's own shell, and git, ripgrep and
 * fastfetch run as the real executables bundled in the APK's native library directory
 * (libtool_<name>.so); every other tool is refused with a message that says how to get it.
 *
 * ARTCRAFT_COIMANIDE_TERMUX_SHIM_V2
 */
#define _GNU_SOURCE
#ifdef __ANDROID__
#include <android/api-level.h>
#endif
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#define PATH_MAX_LEN 1024
#define TOOL_MAX 256
#define TERMUX_BASH "/data/data/com.termux/files/usr/bin/bash"
#define TERMUX_HOME "/data/data/com.termux/files/home"
#define DEFAULT_PUBLIC "/sdcard/Documents/RSCodeTermux"
/* Shared storage as the proot containers see it (host tests build with another folder). */
#ifndef SHARED_ROOT
#define SHARED_ROOT "/storage/emulated/0"
#endif

static char g_kill_path[PATH_MAX_LEN];
static char g_alive_path[PATH_MAX_LEN];
static char g_size_path[PATH_MAX_LEN];
static volatile sig_atomic_t g_stop = 0;
static volatile sig_atomic_t g_remote_done = 0;
static volatile sig_atomic_t g_winch = 0;

static void fail(const char *format, ...) {
    va_list args;
    va_start(args, format);
    fprintf(stderr, "RSCode: ");
    vfprintf(stderr, format, args);
    fprintf(stderr, "\n");
    va_end(args);
}

static long long now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (long long)ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL;
}

static void sleep_ms(long ms) {
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (ms % 1000) * 1000000L;
    nanosleep(&ts, NULL);
}

static void get_random_token(char *out, size_t hex_chars) {
    size_t byte_count = hex_chars / 2;
    uint8_t bytes[32];
    if (byte_count > sizeof(bytes)) byte_count = sizeof(bytes);
    int fd = open("/dev/urandom", O_RDONLY);
    if (fd >= 0) {
        ssize_t n = read(fd, bytes, byte_count);
        close(fd);
        if (n == (ssize_t)byte_count) {
            for (size_t i = 0; i < byte_count; i++) {
                snprintf(out + i * 2, 3, "%02x", bytes[i]);
            }
            out[hex_chars] = '\0';
            return;
        }
    }
    long long stamp = now_ms();
    snprintf(out, hex_chars + 1, "%08x%08x%08x%08x", (unsigned)getpid(), (unsigned)stamp, (unsigned)(stamp >> 32), (unsigned)rand());
}

static int mkdirs(const char *path) {
    char buffer[PATH_MAX_LEN];
    if (strlen(path) >= sizeof(buffer)) return -1;
    snprintf(buffer, sizeof(buffer), "%s", path);
    for (char *p = buffer + 1; *p; p++) {
        if (*p != '/') continue;
        *p = '\0';
        if (mkdir(buffer, 0700) != 0 && errno != EEXIST) return -1;
        *p = '/';
    }
    if (mkdir(buffer, 0700) != 0 && errno != EEXIST) return -1;
    return 0;
}

static int write_file(const char *path, const char *data, size_t length) {
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return -1;
    size_t written = 0;
    while (written < length) {
        ssize_t n = write(fd, data + written, length - written);
        if (n < 0) {
            if (errno == EINTR) continue;
            close(fd);
            return -1;
        }
        written += (size_t)n;
    }
    close(fd);
    return 0;
}

static int read_file(const char *path, char *buffer, size_t capacity) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return -1;
    ssize_t n;
    size_t used = 0;
    while (used + 1 < capacity && (n = read(fd, buffer + used, capacity - used - 1)) > 0) used += (size_t)n;
    close(fd);
    buffer[used] = '\0';
    return (int)used;
}

static bool file_exists(const char *path) {
    return access(path, F_OK) == 0;
}

static void touch_file(const char *path) {
    int fd = open(path, O_WRONLY | O_CREAT, 0600);
    if (fd >= 0) close(fd);
}

/* Removes one scratch directory (files first, then the directory). The shim owns it, and the
 * broker sweeps anything a killed process left behind. */
static void remove_tree(const char *path) {
    DIR *dir = opendir(path);
    if (!dir) {
        unlink(path);
        return;
    }
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL) {
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) continue;
        char child[PATH_MAX_LEN];
        snprintf(child, sizeof(child), "%s/%s", path, entry->d_name);
        struct stat info;
        if (lstat(child, &info) == 0 && S_ISDIR(info.st_mode))
            remove_tree(child);
        else
            unlink(child);
    }
    closedir(dir);
    rmdir(path);
}

/* Ends a Termux request's scratch folder. run.sh claims its request with a plain `mkdir
 * <scratch>/claim` (no -p), so the claim must stay unavailable from the moment the request ends:
 * remove_tree() deletes `claim` first and the folder last, and in that gap a late or re-sent copy
 * could claim again and run the command a second time. Renaming the folder away first is atomic;
 * from then on a late `mkdir <scratch>/claim` always fails, and the tombstone can be removed at
 * leisure (the broker's sweep removes one a killed shim left behind). */
static void retire_scratch(const char *scratch) {
    char dead[PATH_MAX_LEN];
    int written = snprintf(dead, sizeof(dead), "%s.dead.%d", scratch, (int)getpid());
    if (written > 0 && (size_t)written < sizeof(dead) && rename(scratch, dead) == 0) {
        sleep_ms(200); /* lets the service finish closing its own files */
        remove_tree(dead);
    } else {
        remove_tree(scratch);
    }
}

static void shell_quote(FILE *file, const char *text) {
    fputc('\'', file);
    for (const char *p = text; *p; p++) {
        if (*p == '\'')
            fputs("'\\''", file);
        else
            fputc(*p, file);
    }
    fputc('\'', file);
}

static bool env_forwarded(const char *name) {
    /* The locale is deliberately not forwarded: Termux's own locale files live in packages the
     * user may not have installed, and a shell that is told about a locale it does not know
     * prints "setlocale: LC_ALL: cannot change locale (en-GB)" on every start. */
    static const char *prefixes[] = {
        "GIT_", "GH_", "CARGO_", "RUST", "PYTHON", "JAVA_", "MIX_", "NODE_", "NPM_",
        "GO", "CC", "CXX", "CFLAGS", "LDFLAGS", "PKG_CONFIG", "TERM", "COLORTERM", "NO_COLOR",
        "CLICOLOR", "FORCE_COLOR", "CI", "PAGER", "EDITOR",
    };
    for (size_t i = 0; i < sizeof(prefixes) / sizeof(prefixes[0]); i++) {
        if (strncmp(name, prefixes[i], strlen(prefixes[i])) == 0) return true;
    }
    return false;
}

static void write_export(FILE *file, const char *entry) {
    const char *equals = strchr(entry, '=');
    if (!equals || equals == entry) return;
    size_t name_length = (size_t)(equals - entry);
    if (name_length >= 128) return;
    char name[128];
    memcpy(name, entry, name_length);
    name[name_length] = '\0';
    for (size_t i = 0; i < name_length; i++) {
        char c = name[i];
        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_'))
            return;
    }
    fputs("export ", file);
    fputs(name, file);
    fputc('=', file);
    shell_quote(file, equals + 1);
    fputc('\n', file);
}

static void on_winch(int signal_number) {
    (void)signal_number;
    g_winch = 1;
}

static void sync_pty_size(int *last_cols, int *last_rows) {
    if (!g_size_path[0]) return;
    struct winsize ws;
    memset(&ws, 0, sizeof(ws));
    if (ioctl(STDIN_FILENO, TIOCGWINSZ, &ws) != 0 && ioctl(STDOUT_FILENO, TIOCGWINSZ, &ws) != 0) return;
    if (ws.ws_col < 2 || ws.ws_row < 2 || ws.ws_col > 1000 || ws.ws_row > 1000) return;
    if ((int)ws.ws_col == *last_cols && (int)ws.ws_row == *last_rows) return;
    *last_cols = (int)ws.ws_col;
    *last_rows = (int)ws.ws_row;
    char buf[32];
    int n = snprintf(buf, sizeof(buf), "%ux%u", (unsigned)ws.ws_col, (unsigned)ws.ws_row);
    if (n <= 0) return;
    char tmp_path[PATH_MAX_LEN + 8];
    snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", g_size_path);
    if (write_file(tmp_path, buf, (size_t)n) == 0) {
        rename(tmp_path, g_size_path);
    }
}

static void on_signal(int signal_number) {
    (void)signal_number;
    g_stop = 1;
    if (g_kill_path[0]) {
        int fd = open(g_kill_path, O_WRONLY | O_CREAT, 0666);
        if (fd >= 0) {
            ssize_t ignored = write(fd, "1", 1);
            (void)ignored;
            close(fd);
        }
    }
}

struct tail_args {
    const char *path;
    int output;
    const char *exit_path;
    const char *result_exit_path;
};

static void *tail_file(void *raw) {
    struct tail_args *args = (struct tail_args *)raw;
    int fd = -1;
    char buffer[65536];
    for (;;) {
        if (fd < 0) {
            fd = open(args->path, O_RDONLY);
            if (fd < 0) {
                if (file_exists(args->exit_path) || file_exists(args->result_exit_path) || g_stop || g_remote_done)
                    break;
                sleep_ms(10);
                continue;
            }
        }
        ssize_t n = read(fd, buffer, sizeof(buffer));
        if (n > 0) {
            size_t written = 0;
            while (written < (size_t)n) {
                ssize_t w = write(args->output, buffer + written, (size_t)n - written);
                if (w < 0) {
                    if (errno == EINTR) continue;
                    break;
                }
                written += (size_t)w;
            }
            continue;
        }
        if (n < 0 && errno == EINTR) continue;
        if (file_exists(args->exit_path) || file_exists(args->result_exit_path) || g_stop || g_remote_done) {
            /* Drain every remaining byte up to EOF after the remote wrote its exit marker so large
             * git diffs/logs or LSP JSON-RPC responses are never truncated at 64 KiB. */
            while ((n = read(fd, buffer, sizeof(buffer))) > 0 || (n < 0 && errno == EINTR)) {
                if (n < 0) continue;
                size_t written = 0;
                while (written < (size_t)n) {
                    ssize_t w = write(args->output, buffer + written, (size_t)n - written);
                    if (w < 0) {
                        if (errno == EINTR) continue;
                        break;
                    }
                    written += (size_t)w;
                }
                if (written < (size_t)n) break;
            }
            break;
        }
        sleep_ms(10);
    }
    if (fd >= 0) close(fd);
    return NULL;
}

struct input_args {
    const char *input_path;
    const char *done_path;
};

/* Copies this process's stdin into the shared file the remote side reads, and marks the end of
 * the stream when there is no more. */
static void *forward_stdin(void *raw) {
    struct input_args *args = (struct input_args *)raw;
    int fd = open(args->input_path, O_WRONLY | O_CREAT | O_APPEND, 0600);
    if (fd < 0) return NULL;
    char buffer[65536];
    for (;;) {
        ssize_t n = read(STDIN_FILENO, buffer, sizeof(buffer));
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        size_t written = 0;
        while (written < (size_t)n) {
            ssize_t w = write(fd, buffer + written, (size_t)n - written);
            if (w < 0) {
                if (errno == EINTR) continue;
                close(fd);
                return NULL;
            }
            written += (size_t)w;
        }
    }
    close(fd);
    touch_file(args->done_path);
    return NULL;
}

static void *heartbeat(void *raw) {
    (void)raw;
    /* The watchdog on the other side reads this file's *contents* (a timestamp in seconds), not
     * its modification time: shared storage caches file attributes, so an mtime can lag behind
     * by seconds and would look like a stalled session. */
    while (!g_stop && !g_remote_done) {
        char stamp[32];
        snprintf(stamp, sizeof(stamp), "%lld", (long long)time(NULL));
        write_file(g_alive_path, stamp, strlen(stamp));
        for (int i = 0; i < 20 && !g_stop && !g_remote_done; i++) sleep_ms(100);
    }
    touch_file(g_alive_path);
    return NULL;
}

static int read_exit_code(const char *path) {
    char buffer[64];
    if (read_file(path, buffer, sizeof(buffer)) <= 0) return -1;
    char *end = NULL;
    long value = strtol(buffer, &end, 10);
    if (end == buffer) return -1;
    return (int)value;
}

/* Whether Termux can see this path at all: shared storage and Termux's own files directory are
 * directly reachable from Termux's UID. */
static bool path_is_shared(const char *path) {
    static const char *default_roots = "/storage:/sdcard:/data/data/com.termux:/data/user/0/com.termux";
    const char *roots = getenv("RSCODE_TERMUX_SHARED_ROOTS");
    if (!roots || !*roots) roots = default_roots;
    const char *cursor = roots;
    while (*cursor) {
        const char *end = strchr(cursor, ':');
        size_t length = end ? (size_t)(end - cursor) : strlen(cursor);
        if (length > 0 && strncmp(path, cursor, length) == 0) {
            char next = path[length];
            if (next == '/' || next == '\0') return true;
        }
        if (!end) break;
        cursor = end + 1;
    }
    return false;
}

#define MAX_MOUNTS 32
struct mount_entry {
    char mirror[PATH_MAX_LEN];
    char termux[PATH_MAX_LEN];
    size_t mirror_len;
};
static struct mount_entry g_mounts[MAX_MOUNTS];
static size_t g_mount_count = 0;

static void load_mounts(const char *request_root) {
    g_mount_count = 0;
    char mounts_path[PATH_MAX_LEN];
    snprintf(mounts_path, sizeof(mounts_path), "%s/mounts.tsv", request_root);
    FILE *f = fopen(mounts_path, "r");
    if (!f) return;
    char line[PATH_MAX_LEN * 2 + 8];
    while (g_mount_count < MAX_MOUNTS && fgets(line, sizeof(line), f)) {
        size_t len = strlen(line);
        while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r')) line[--len] = '\0';
        char *tab = strchr(line, '\t');
        if (!tab || tab == line) continue;
        *tab = '\0';
        const char *mirror = line;
        char *termux = tab + 1;
        char *tab2 = strchr(termux, '\t');
        if (tab2) *tab2 = '\0';
        if (!mirror[0] || !termux[0]) continue;
        snprintf(g_mounts[g_mount_count].mirror, PATH_MAX_LEN, "%s", mirror);
        snprintf(g_mounts[g_mount_count].termux, PATH_MAX_LEN, "%s", termux);
        g_mounts[g_mount_count].mirror_len = strlen(g_mounts[g_mount_count].mirror);
        g_mount_count++;
    }
    fclose(f);
}

static bool match_mount_prefix(const char *text, const struct mount_entry *m) {
    if (strncmp(text, m->mirror, m->mirror_len) != 0) return false;
    char next = text[m->mirror_len];
    return next == '\0' || next == '/' || next == ':';
}

/* Rewrites `<mirror>/...`, `file://<mirror>/...`, or `--flag=<mirror>/...` to the real Termux
 * path inside `/data/data/com.termux/files/...`. */
static const char *translate_arg(const char *input, char *out, size_t cap) {
    if (g_mount_count == 0 || !input || !*input) return input;
    for (size_t i = 0; i < g_mount_count; i++) {
        const struct mount_entry *m = &g_mounts[i];
        /* Direct prefix match */
        if (match_mount_prefix(input, m)) {
            snprintf(out, cap, "%s%s", m->termux, input + m->mirror_len);
            return out;
        }
        /* file:// URI match */
        if (strncmp(input, "file://", 7) == 0 && match_mount_prefix(input + 7, m)) {
            snprintf(out, cap, "file://%s%s", m->termux, input + 7 + m->mirror_len);
            return out;
        }
        /* Flag/path like `-C/mirror/path` or `--manifest-path=/mirror/path` */
        const char *hit = strstr(input, m->mirror);
        if (hit && hit > input && (hit[-1] == '=' || (hit - input == 2 && input[0] == '-'))) {
            size_t prefix_len = (size_t)(hit - input);
            if (match_mount_prefix(hit, m)) {
                snprintf(out, cap, "%.*s%s%s", (int)prefix_len, input, m->termux, hit + m->mirror_len);
                return out;
            }
        }
    }
    return input;
}

/* --- proot backend ---------------------------------------------------------
 * When the first-run setup selects a proot container, tool invocations and the
 * terminal are executed directly through the bundled proot binary instead of
 * being forwarded to Termux. The proot binary, its loader, talloc and
 * libandroid-shmem are in the APK native library directory; writable runtime
 * libraries (libtalloc.so.2 etc.) live in files/proot/lib.
 */

static void trim_line(char *text) {
    size_t len = strlen(text);
    while (len > 0 && (text[len - 1] == '\n' || text[len - 1] == '\r' || text[len - 1] == ' ' || text[len - 1] == '\t')) {
        text[--len] = '\0';
    }
}

static bool read_backend_line(char *out, size_t capacity) {
    const char *path = getenv("RSCODE_BACKEND_FILE");
    if (!path || !*path) return false;
    FILE *file = fopen(path, "r");
    if (!file) return false;
    bool ok = fgets(out, (int)capacity, file) != NULL;
    fclose(file);
    if (!ok) return false;
    trim_line(out);
    return out[0] != '\0';
}

static bool valid_distro_id(const char *id) {
    if (!id || !*id) return false;
    for (const char *p = id; *p; p++) {
        char c = *p;
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_')) return false;
    }
    return true;
}

static bool path_has_prefix(const char *path, const char *prefix) {
    size_t length = strlen(prefix);
    if (strncmp(path, prefix, length) != 0) return false;
    char next = path[length];
    return next == '\0' || next == '/';
}

static void ensure_rootfs_dir(const char *rootfs, const char *guest) {
    if (!rootfs || !guest || guest[0] != '/') return;
    char path[PATH_MAX_LEN * 2 + 2];
    int written = snprintf(path, sizeof(path), "%s%s", rootfs, guest);
    if (written > 0 && (size_t)written < sizeof(path)) mkdirs(path);
}

static bool readable_host_dir(const char *path) {
    return access(path, F_OK) == 0;
}

static bool is_directory(const char *path) {
    struct stat info;
    return stat(path, &info) == 0 && S_ISDIR(info.st_mode);
}

/* A growing, NULL-terminated argv: the binds depend on how many projects are open, and a tool can
 * take any number of arguments. */
struct arg_list {
    char **items;
    int count;
    int capacity;
    bool overflow;
};

static void add_arg(struct arg_list *list, const char *format, ...) {
    if (list->overflow) return;
    if (list->count + 2 > list->capacity) {
        int capacity = list->capacity ? list->capacity * 2 : 64;
        char **items = realloc(list->items, (size_t)capacity * sizeof(char *));
        if (!items) {
            list->overflow = true;
            return;
        }
        list->items = items;
        list->capacity = capacity;
    }
    va_list args;
    va_start(args, format);
    char *value = NULL;
    if (vasprintf(&value, format, args) < 0) value = NULL;
    va_end(args);
    if (!value) {
        list->overflow = true;
        return;
    }
    list->items[list->count++] = value;
    list->items[list->count] = NULL;
}

/* The integrated terminal makes its pty raw for the Termux relay (Termux's own pty handles the
 * line discipline there). A program that reads this pty directly (Android's shell, or proot's)
 * needs the usual cooked settings: echo, line editing, Ctrl-C as SIGINT, CR/LF translation. */
static void make_terminal_cooked(int fd) {
    struct termios settings;
    if (!isatty(fd) || tcgetattr(fd, &settings) != 0) return;
    settings.c_iflag |= ICRNL | IXON | IUTF8;
    settings.c_iflag &= ~(INLCR | IGNCR);
    settings.c_oflag |= OPOST | ONLCR;
    settings.c_lflag |= ISIG | ICANON | ECHO | ECHOE | ECHOK | IEXTEN | ECHOCTL | ECHOKE;
    settings.c_cflag |= CREAD | CS8;
    settings.c_cc[VMIN] = 1;
    settings.c_cc[VTIME] = 0;
    tcsetattr(fd, TCSANOW, &settings);
}

/* --- Python in containers ---------------------------------------------------
 * The Python extension and "Run/Debug Python File" use the interpreter RSCode's Android side
 * puts on PATH (<files>/bin/python3, a link to this shim), by that path. Inside a container that
 * path is a link to a file the container cannot see. */

/* How to install Python (with the venv module and pip) in a distro of the installer, or NULL for
 * a distro this build does not know. Debian splits venv and pip out of python3, and its image
 * ships without package lists; the package manager is the installer's sudo wrapper. */
static const char *python_install_hint(const char *distro) {
    if (strcmp(distro, "debian") == 0 || strcmp(distro, "ubuntu") == 0)
        return "apt update && apt install python3 python3-venv python3-pip";
    if (strcmp(distro, "alpine") == 0) return "apk update && apk add python3 py3-pip";
    if (strcmp(distro, "fedora") == 0) return "dnf install python3 python3-pip";
    if (strcmp(distro, "arch") == 0 || strcmp(distro, "archlinux") == 0) return "pacman -Sy python python-pip";
    if (strcmp(distro, "manjaro") == 0) return "pacman -Sy python python-pip";
    if (strcmp(distro, "gentoo") == 0) return "emerge --noreplace dev-lang/python dev-python/pip";
    return NULL;
}

static bool is_python_tool(const char *tool) {
    return strncmp(tool, "python", 6) == 0 || strncmp(tool, "pip", 3) == 0;
}

/* The container sees these scripts at <files>/bin: each runs the container's own interpreter,
 * the project's .venv first. Returns 0 when `dir` holds them. */
static int write_container_launchers(const char *dir) {
    static const char *names[] = { "python", "python3", "pip", "pip3" };
    if (mkdirs(dir) != 0) return -1;
    for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
        const char *name = names[i];
        char script[2048];
        int length = snprintf(script, sizeof(script),
            "#!/bin/sh\n"
            "# RSCode: %s, called by the path of RSCode's Android launcher inside the container.\n"
            "for venv in \"$VIRTUAL_ENV\" \"$PWD/.venv\"; do\n"
            "  if [ -n \"$venv\" ] && [ -x \"$venv/bin/%s\" ]; then exec \"$venv/bin/%s\" \"$@\"; fi\n"
            "done\n"
            "for dir in /usr/local/bin /usr/bin /bin; do\n"
            "  if [ -x \"$dir/%s\" ]; then exec \"$dir/%s\" \"$@\"; fi\n"
            "done\n"
            "echo \"RSCode: %s is not installed in this container.\" >&2\n"
            "exit 127\n",
            name, name, name, name, name, name);
        if (length <= 0 || (size_t)length >= sizeof(script)) return -1;
        char path[PATH_MAX_LEN + 32];
        snprintf(path, sizeof(path), "%s/%s", dir, name);
        char current[2048];
        if (read_file(path, current, sizeof(current)) != length || memcmp(current, script, (size_t)length) != 0) {
            if (write_file(path, script, (size_t)length) != 0) return -1;
        }
        if (chmod(path, 0700) != 0) return -1;
    }
    return 0;
}

#define MAX_VENV_BINDS 16

/* A project in shared storage gets a working `.venv`: Android's shared storage has no symlinks,
 * and Python's venv always makes some (lib64 -> lib, bin/python -> python3), so
 * `python3 -m venv .venv` fails there. The container sees a folder in its own storage at
 * <project>/.venv instead, one per project, kept with the distro (<distro dir>/venvs), under both
 * names of shared storage (/storage/emulated/0 and /sdcard). `bound` remembers the projects
 * already bound. The mount points are created in the rootfs too, as for every other bind. */
static void bind_project_venv(struct arg_list *list, const char *rootfs, const char *distro_dir,
                              const char *project, bool have_sdcard,
                              char bound[][PATH_MAX_LEN], int *bound_count) {
    if (!project || !project[0] || strchr(project, ':') || strchr(project, '\n')) return;
    char canonical[PATH_MAX_LEN];
    if (path_has_prefix(project, "/sdcard")) {
        snprintf(canonical, sizeof(canonical), SHARED_ROOT "%s", project + strlen("/sdcard"));
    } else if (path_has_prefix(project, "/storage/self/primary")) {
        snprintf(canonical, sizeof(canonical), SHARED_ROOT "%s", project + strlen("/storage/self/primary"));
    } else {
        snprintf(canonical, sizeof(canonical), "%s", project);
    }
    size_t length = strlen(canonical);
    while (length > 1 && canonical[length - 1] == '/') canonical[--length] = '\0';
    /* Only a project folder: never shared storage's own top folder. */
    if (!path_has_prefix(canonical, SHARED_ROOT) || strcmp(canonical, SHARED_ROOT) == 0
        || !is_directory(canonical)) {
        return;
    }
    for (int i = 0; i < *bound_count; i++) {
        if (strcmp(bound[i], canonical) == 0) return;
    }
    if (*bound_count >= MAX_VENV_BINDS) return;
    snprintf(bound[(*bound_count)++], PATH_MAX_LEN, "%s", canonical);
    uint64_t hash = 14695981039346656037ULL; /* FNV-1a of the project path */
    for (const char *c = canonical; *c; c++) hash = (hash ^ (unsigned char)*c) * 1099511628211ULL;
    char backing[PATH_MAX_LEN];
    snprintf(backing, sizeof(backing), "%s/venvs/%016llx", distro_dir, (unsigned long long)hash);
    if (mkdirs(backing) != 0) return;
    add_arg(list, "--bind=%s:%s/.venv", backing, canonical);
    char guest[PATH_MAX_LEN + 8];
    snprintf(guest, sizeof(guest), "%s/.venv", canonical);
    ensure_rootfs_dir(rootfs, guest);
    if (have_sdcard) {
        add_arg(list, "--bind=%s:/sdcard%s/.venv", backing, canonical + strlen(SHARED_ROOT));
        snprintf(guest, sizeof(guest), "/sdcard%s/.venv", canonical + strlen(SHARED_ROOT));
        ensure_rootfs_dir(rootfs, guest);
    }
}

/* Whether a folder is a project root worth its own .venv: a terminal that starts in a project's
 * subfolder still gets the project's environment. */
static bool looks_like_project(const char *dir) {
    static const char *markers[] = {
        ".git", "pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Pipfile",
    };
    for (size_t i = 0; i < sizeof(markers) / sizeof(markers[0]); i++) {
        char path[PATH_MAX_LEN + 32];
        snprintf(path, sizeof(path), "%s/%s", dir, markers[i]);
        if (access(path, F_OK) == 0) return true;
    }
    return false;
}

static int run_proot_exec(int argc, char **argv, const char *tool, const char *distro) {
    const char *base = getenv("RSCODE_PROOT_BASE");
    const char *bin = getenv("RSCODE_PROOT_BIN");
    const char *loader = getenv("RSCODE_PROOT_LOADER");
    const char *lib = getenv("RSCODE_PROOT_LIB");
    const char *tmp = getenv("RSCODE_PROOT_TMP");
    if (!base || !*base || !bin || !*bin || !loader || !*loader || !lib || !*lib || !tmp || !*tmp) {
        fail("Proot runtime environment is incomplete.");
        return 127;
    }
    char rootfs[PATH_MAX_LEN];
    char resolv[PATH_MAX_LEN];
    snprintf(rootfs, sizeof(rootfs), "%s/%s/rootfs", base, distro);
    snprintf(resolv, sizeof(resolv), "%s/resolv.conf", base);
    if (access(rootfs, F_OK) != 0) {
        fail("Proot container '%s' is not installed at %s.", distro, rootfs);
        return 127;
    }

    char host_cwd[PATH_MAX_LEN];
    if (!getcwd(host_cwd, sizeof(host_cwd))) snprintf(host_cwd, sizeof(host_cwd), "/root");
    char files_dir[PATH_MAX_LEN];
    snprintf(files_dir, sizeof(files_dir), "%s", base);
    char *last_slash = strrchr(files_dir, '/');
    if (last_slash) *last_slash = '\0';
    char alt_files[PATH_MAX_LEN] = "";
    if (strncmp(files_dir, "/data/user/0/", 13) == 0) {
        snprintf(alt_files, sizeof(alt_files), "/data/data/%s", files_dir + 13);
    }
    const char *guest_cwd = "/home/rscode";
    if (path_has_prefix(host_cwd, SHARED_ROOT) || path_has_prefix(host_cwd, "/sdcard") ||
        path_has_prefix(host_cwd, "/storage/self/primary") || path_has_prefix(host_cwd, files_dir) ||
        (alt_files[0] && path_has_prefix(host_cwd, alt_files))) {
        guest_cwd = host_cwd;
    }

    /* Proot only binds onto mount points that already exist in the rootfs. Fresh
     * Fedora/Alpine/Arch images have no Android directories, so create the targets
     * before adding the binds (otherwise shared storage and app-private files are
     * silently missing inside the container). */
    ensure_rootfs_dir(rootfs, guest_cwd);
    ensure_rootfs_dir(rootfs, files_dir);
    if (alt_files[0]) ensure_rootfs_dir(rootfs, alt_files);
    ensure_rootfs_dir(rootfs, "/storage/emulated/0");
    ensure_rootfs_dir(rootfs, "/sdcard");
    ensure_rootfs_dir(rootfs, "/proc");
    ensure_rootfs_dir(rootfs, "/sys");
    ensure_rootfs_dir(rootfs, "/dev");
    ensure_rootfs_dir(rootfs, "/tmp");
    ensure_rootfs_dir(rootfs, "/etc");
    if (readable_host_dir("/system")) ensure_rootfs_dir(rootfs, "/system");
    if (readable_host_dir("/apex")) ensure_rootfs_dir(rootfs, "/apex");
    if (readable_host_dir("/system_ext")) ensure_rootfs_dir(rootfs, "/system_ext");
    if (readable_host_dir("/product")) ensure_rootfs_dir(rootfs, "/product");
    if (readable_host_dir("/vendor")) ensure_rootfs_dir(rootfs, "/vendor");
    if (readable_host_dir("/odm")) ensure_rootfs_dir(rootfs, "/odm");
    if (access(resolv, F_OK) == 0) {
        char guest_resolv[PATH_MAX_LEN * 2 + 32];
        snprintf(guest_resolv, sizeof(guest_resolv), "%s/etc/resolv.conf", rootfs);
        if (!file_exists(guest_resolv)) touch_file(guest_resolv);
    }

    setenv("PROOT_LOADER", loader, 1);
    setenv("PROOT_TMP_DIR", tmp, 1);
    setenv("PROOT_NO_SECCOMP", "1", 1);
    const char *old_lib = getenv("LD_LIBRARY_PATH");
    size_t lib_len = strlen(lib) + (old_lib && *old_lib ? strlen(old_lib) + 1 : 0) + 1;
    char *lib_path = malloc(lib_len);
    if (!lib_path) {
        fail("Not enough memory to start proot.");
        return 127;
    }
    if (old_lib && *old_lib) snprintf(lib_path, lib_len, "%s:%s", lib, old_lib);
    else snprintf(lib_path, lib_len, "%s", lib);
    setenv("LD_LIBRARY_PATH", lib_path, 1);

    char rootfs_arg[PATH_MAX_LEN + 32];
    char cwd_arg[PATH_MAX_LEN + 32];
    char resolv_arg[PATH_MAX_LEN + 64];
    char files_bind[PATH_MAX_LEN * 2 + 32];
    char files_bind_arg[PATH_MAX_LEN * 2 + 40];
    char alt_bind_arg[PATH_MAX_LEN * 2 + 40];
    snprintf(rootfs_arg, sizeof(rootfs_arg), "--rootfs=%s", rootfs);
    snprintf(cwd_arg, sizeof(cwd_arg), "--cwd=%s", guest_cwd);
    snprintf(resolv_arg, sizeof(resolv_arg), "--bind=%s:/etc/resolv.conf", resolv);
    snprintf(files_bind, sizeof(files_bind), "%s:%s", files_dir, files_dir);
    snprintf(files_bind_arg, sizeof(files_bind_arg), "--bind=%s", files_bind);
    if (alt_files[0]) snprintf(alt_bind_arg, sizeof(alt_bind_arg), "--bind=%s:%s", alt_files, alt_files);

    /* Python (see write_container_launchers and bind_project_venv). They are binds nested in the
     * ones above, so they are added after them. */
    struct arg_list python_binds = { .items = NULL, .count = 0, .capacity = 0, .overflow = false };
    {
        char distro_dir[PATH_MAX_LEN];
        snprintf(distro_dir, sizeof(distro_dir), "%s/%s", base, distro);
        bool have_sdcard = access(SHARED_ROOT, F_OK) == 0;
        /* <files>/bin under every name of the data directory: the container's own interpreters
         * by the launcher path extensions use. */
        char launchers[PATH_MAX_LEN + 16];
        snprintf(launchers, sizeof(launchers), "%s/launchers", distro_dir);
        if (!strchr(files_dir, ':') && write_container_launchers(launchers) == 0) {
            char guest_bin[PATH_MAX_LEN + 8];
            snprintf(guest_bin, sizeof(guest_bin), "%s/bin", files_dir);
            ensure_rootfs_dir(rootfs, guest_bin);
            add_arg(&python_binds, "--bind=%s:%s", launchers, guest_bin);
            if (alt_files[0]) {
                snprintf(guest_bin, sizeof(guest_bin), "%s/bin", alt_files);
                ensure_rootfs_dir(rootfs, guest_bin);
                add_arg(&python_binds, "--bind=%s:%s", launchers, guest_bin);
            }
        }
        /* Working `.venv` folders for projects in shared storage: the working directory, the
         * project folders above it, and any folders the app lists in RSCODE_WORKSPACE_FOLDERS
         * (one per line), so a terminal that starts elsewhere and cds into the project gets one
         * too. */
        static char venv_bound[MAX_VENV_BINDS][PATH_MAX_LEN];
        int venv_bound_count = 0;
        if (strcmp(guest_cwd, host_cwd) == 0) {
            bind_project_venv(&python_binds, rootfs, distro_dir, host_cwd, have_sdcard, venv_bound,
                              &venv_bound_count);
            char parent[PATH_MAX_LEN];
            snprintf(parent, sizeof(parent), "%s", host_cwd);
            for (int depth = 0; depth < 8; depth++) {
                char *slash = strrchr(parent, '/');
                if (!slash || slash == parent) break;
                *slash = '\0';
                if (looks_like_project(parent)) {
                    bind_project_venv(&python_binds, rootfs, distro_dir, parent, have_sdcard, venv_bound,
                                      &venv_bound_count);
                }
            }
        }
        const char *workspace = getenv("RSCODE_WORKSPACE_FOLDERS");
        if (workspace && *workspace) {
            char *folders = strdup(workspace);
            char *save = NULL;
            for (char *folder = folders ? strtok_r(folders, "\n", &save) : NULL; folder;
                 folder = strtok_r(NULL, "\n", &save)) {
                bind_project_venv(&python_binds, rootfs, distro_dir, folder, have_sdcard, venv_bound,
                                  &venv_bound_count);
            }
            free(folders);
        }
    }

    char term_env[256];
    const char *term = getenv("TERM");
    if (!term || !*term) term = "xterm-256color";
    snprintf(term_env, sizeof(term_env), "TERM=%s", term);

    size_t max_args = (size_t)argc + 96 + (size_t)python_binds.count;
    char **args = calloc(max_args, sizeof(char *));
    if (!args) {
        fail("Not enough memory to start proot.");
        return 127;
    }
    size_t n = 0;
    char python_script[1024];
#define ADD_ARG(value) do { if (n + 2 < max_args) args[n++] = (char *)(value); } while (0)
    ADD_ARG(bin);
    ADD_ARG("-L");
    ADD_ARG("--kernel-release=6.2.1-PRoot-Distro");
    ADD_ARG("--link2symlink");
    ADD_ARG("--kill-on-exit");
    ADD_ARG("--sysvipc");
    ADD_ARG(rootfs_arg);
    ADD_ARG("--change-id=1000:1000");
    ADD_ARG(cwd_arg);
    ADD_ARG("--bind=/dev");
    ADD_ARG("--bind=/dev/urandom:/dev/random");
    ADD_ARG("--bind=/proc");
    ADD_ARG("--bind=/proc/self/fd:/dev/fd");
    ADD_ARG("--bind=/proc/self/fd/0:/dev/stdin");
    ADD_ARG("--bind=/proc/self/fd/1:/dev/stdout");
    ADD_ARG("--bind=/proc/self/fd/2:/dev/stderr");
    ADD_ARG("--bind=/sys");
    if (access(resolv, F_OK) == 0) ADD_ARG(resolv_arg);
    if (access("/storage/emulated/0", F_OK) == 0) {
        ADD_ARG("--bind=/storage/emulated/0:/storage/emulated/0");
        ADD_ARG("--bind=/storage/emulated/0:/sdcard");
    }
    if (readable_host_dir("/system")) ADD_ARG("--bind=/system:/system");
    if (readable_host_dir("/apex")) ADD_ARG("--bind=/apex:/apex");
    if (readable_host_dir("/system_ext")) ADD_ARG("--bind=/system_ext:/system_ext");
    if (readable_host_dir("/product")) ADD_ARG("--bind=/product:/product");
    if (readable_host_dir("/vendor")) ADD_ARG("--bind=/vendor:/vendor");
    if (readable_host_dir("/odm")) ADD_ARG("--bind=/odm:/odm");
    ADD_ARG(files_bind_arg);
    if (alt_files[0]) ADD_ARG(alt_bind_arg);
    for (int i = 0; i < python_binds.count; i++) ADD_ARG(python_binds.items[i]);
    ADD_ARG("/usr/bin/env");
    ADD_ARG("-i");
    ADD_ARG("HOME=/home/rscode");
    ADD_ARG("USER=rscode");
    ADD_ARG("LOGNAME=rscode");
    ADD_ARG("SHELL=/bin/bash");
    ADD_ARG("LANG=C.UTF-8");
    ADD_ARG(term_env);
    ADD_ARG("TMPDIR=/tmp");
    ADD_ARG("PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin");
    ADD_ARG("GODEBUG=netdns=go");
    ADD_ARG("GIT_CONFIG_COUNT=2");
    ADD_ARG("GIT_CONFIG_KEY_0=safe.directory");
    ADD_ARG("GIT_CONFIG_VALUE_0=*");
    ADD_ARG("GIT_CONFIG_KEY_1=core.filemode");
    ADD_ARG("GIT_CONFIG_VALUE_1=false");

    if (strcmp(tool, "__terminal__") == 0) {
        char bash_path[PATH_MAX_LEN];
        struct stat bash_info;
        snprintf(bash_path, sizeof(bash_path), "%s/bin/bash", rootfs);
        if (lstat(bash_path, &bash_info) == 0) ADD_ARG("/bin/bash");
        else ADD_ARG("/bin/sh");
        ADD_ARG("-l");
    } else if (is_python_tool(tool)) {
        /* Programs started from a project use its virtual environment, as an activated shell
         * would: the Python extension, pip and agents' commands then get the project's packages.
         * A missing interpreter says how to install it in this distro. */
        const char *hint = python_install_hint(distro);
        char install[256] = "";
        if (hint) snprintf(install, sizeof(install), " Install it there with: %s", hint);
        snprintf(python_script, sizeof(python_script),
            "if [ -x \"$PWD/.venv/bin/python\" ]; then VIRTUAL_ENV=\"$PWD/.venv\"; "
            "PATH=\"$VIRTUAL_ENV/bin:$PATH\"; export VIRTUAL_ENV PATH; fi; "
            "command -v \"$0\" >/dev/null 2>&1 || { echo \"RSCode: Python is missing ('$0' is not "
            "installed in the %s container).%s\" >&2; exit 127; }; exec \"$0\" \"$@\"",
            distro, install);
        ADD_ARG("/bin/sh");
        ADD_ARG("-c");
        ADD_ARG(python_script);
        ADD_ARG(tool);
        for (int i = 1; i < argc; i++) ADD_ARG(argv[i]);
    } else {
        ADD_ARG(tool);
        for (int i = 1; i < argc; i++) ADD_ARG(argv[i]);
    }
    args[n] = NULL;
#undef ADD_ARG
    execv(bin, args);
    fail("Cannot start proot: %s", strerror(errno));
    return 127;
}

/* --- built-in Android backend ----------------------------------------------
 * No Linux environment: the terminal is Android's shell, and git, rg and fastfetch are real
 * executables shipped beside this shim. */

#define ANDROID_SHELL "/system/bin/sh"

/* The built-in tools ship as executables in the APK's native library directory
 * (libtool_<name>.so, the only place an app may exec from). */
static const char *bundled_tool_library(const char *tool) {
    if (strcmp(tool, "git") == 0) return "libtool_git.so";
    if (strcmp(tool, "rg") == 0) return "libtool_rg.so";
    if (strcmp(tool, "fastfetch") == 0) return "libtool_fastfetch.so";
    return NULL;
}

/* Adds one GIT_CONFIG_KEY_n/VALUE_n pair after any the caller already set. */
static void add_git_config(const char *key, const char *value) {
    const char *count_text = getenv("GIT_CONFIG_COUNT");
    long count = count_text ? strtol(count_text, NULL, 10) : 0;
    if (count < 0 || count > 1000) count = 0;
    char name[64];
    snprintf(name, sizeof(name), "GIT_CONFIG_KEY_%ld", count);
    setenv(name, key, 1);
    snprintf(name, sizeof(name), "GIT_CONFIG_VALUE_%ld", count);
    setenv(name, value, 1);
    char next[32];
    snprintf(next, sizeof(next), "%ld", count + 1);
    setenv("GIT_CONFIG_COUNT", next, 1);
}

/* The app's files directory: the folder holding the backend file the Activity writes. */
static bool app_files_dir(char *out, size_t capacity) {
    const char *backend_file = getenv("RSCODE_BACKEND_FILE");
    if (!backend_file || !*backend_file) return false;
    snprintf(out, capacity, "%s", backend_file);
    char *slash = strrchr(out, '/');
    if (!slash || slash == out) return false;
    *slash = '\0';
    return true;
}

/* The directory this executable lives in (the APK's native library directory). `out` holds
 * PATH_MAX bytes. */
static bool own_directory(char out[PATH_MAX]) {
    ssize_t length = readlink("/proc/self/exe", out, PATH_MAX - 1);
    if (length <= 0) return false;
    out[length] = '\0';
    char *slash = strrchr(out, '/');
    if (!slash) return false;
    *slash = '\0';
    return true;
}

/* Replaces this process with a built-in tool. Returns only when it is not in this build (the
 * caller then refuses the name) or cannot start. */
static int run_bundled_tool(const char *tool, char **argv) {
    const char *library = bundled_tool_library(tool);
    if (!library) return -1;
    char self_dir[PATH_MAX];
    if (!own_directory(self_dir)) return -1;
    char binary[PATH_MAX + 64];
    snprintf(binary, sizeof(binary), "%s/%s", self_dir, library);
    if (!file_exists(binary)) return -1;
#ifdef __ANDROID__
    /* fastfetch's official Android build decodes images with AImageDecoder (Android 11). */
    if (strcmp(tool, "fastfetch") == 0 && android_get_device_api_level() < 30) {
        fail("the built-in fastfetch needs Android 11 or newer.");
        return 127;
    }
#endif

    if (strcmp(tool, "git") == 0) {
        /* git's helpers, templates and CA bundle: the Activity extracts them to files/git. */
        char files_dir[PATH_MAX_LEN];
        if (app_files_dir(files_dir, sizeof(files_dir))) {
            char path[PATH_MAX_LEN * 2];
            snprintf(path, sizeof(path), "%s/git/libexec/git-core", files_dir);
            if (is_directory(path)) setenv("GIT_EXEC_PATH", path, 1);
            snprintf(path, sizeof(path), "%s/git/share/git-core/templates", files_dir);
            if (is_directory(path) && !getenv("GIT_TEMPLATE_DIR")) setenv("GIT_TEMPLATE_DIR", path, 1);
            snprintf(path, sizeof(path), "%s/git/share/git-minimal/curl-ca-bundle.crt", files_dir);
            if (file_exists(path) && !getenv("GIT_SSL_CAINFO")) setenv("GIT_SSL_CAINFO", path, 1);
        }
        setenv("GIT_CONFIG_NOSYSTEM", "1", 0);
        /* Shared storage reports another owner and synthesises exec bits for every file. */
        add_git_config("safe.directory", "*");
        add_git_config("core.filemode", "false");
        /* Android has no `less`: page through cat rather than fail to start the pager. */
        if (!getenv("GIT_PAGER") && !getenv("PAGER") && !file_exists("/system/bin/less")) {
            setenv("GIT_PAGER", "cat", 1);
        }
    }
    argv[0] = (char *)tool;
    execv(binary, argv);
    fail("cannot start the built-in %s (%s): %s", tool, binary, strerror(errno));
    return 126;
}

/* The built-in backend: the terminal is Android's own shell (mksh), `bash -c ...` runs there too,
 * and anything but git, rg and fastfetch is refused with a message. */
static int run_in_android_shell(const char *tool, bool is_terminal, int argc, char **argv) {
    if (is_terminal) {
        /* The workbench's own pty is raw (it relays to Termux); this shell reads it directly. */
        make_terminal_cooked(STDIN_FILENO);
        /* A caller that gave the shell no terminal (pipes) gets one from the PTY helper. */
        char helper[PATH_MAX + 64];
        char self_dir[PATH_MAX];
        if (!isatty(STDIN_FILENO) && own_directory(self_dir)) {
            snprintf(helper, sizeof(helper), "%s/libptyrun.so", self_dir);
            if (access(helper, X_OK) == 0) {
                execl(helper, "ptyrun", ANDROID_SHELL, (char *)NULL);
            }
        }
        execl(ANDROID_SHELL, "sh", (char *)NULL);
        fail("cannot start %s: %s", ANDROID_SHELL, strerror(errno));
        return 126;
    }
    if (strcmp(tool, "bash") == 0 || strcmp(tool, "sh") == 0) {
        struct arg_list list = { .items = NULL, .count = 0, .capacity = 0, .overflow = false };
        add_arg(&list, "sh");
        for (int i = 1; i < argc; i++) add_arg(&list, "%s", argv[i]);
        if (list.overflow) {
            fail("too many arguments for %s.", ANDROID_SHELL);
            return 126;
        }
        execv(ANDROID_SHELL, list.items);
        fail("cannot start %s: %s", ANDROID_SHELL, strerror(errno));
        return 126;
    }
    fail("'%s' needs a Linux environment. RSCode's built-in Android shell has only git, rg and "
         "fastfetch; choose Termux or a Linux container with \"RSCode: Linux Backend Setup\" in the "
         "Command Palette.",
         tool);
    return 127;
}


int main(int argc, char **argv) {
    const char *tool = getenv("RSCODE_TERMUX_TOOL");
    char derived[64] = "";
    if (!tool || !*tool) {
        /* PATH-resolved copies (libgit.so, librscode_termux_shell.so, ...): the tool is
           the argv[0] basename minus the lib/.so wrapping. */
        tool = "bash";
        const char *base = strrchr(argv[0], '/');
        base = base ? base + 1 : argv[0];
        snprintf(derived, sizeof(derived), "%s", base);
        if (strncmp(derived, "lib", 3) == 0) memmove(derived, derived + 3, strlen(derived) - 2);
        char *dot = strstr(derived, ".so");
        if (dot) *dot = '\0';
        if (strcmp(derived, "rscode_termux_shell") == 0) tool = "__terminal__";
        else if (derived[0] && strcmp(derived, "rscode_termux_shim") != 0) tool = derived;
    }
    if (strcmp(tool, "__terminal__") == 0) {
        /* Shell-environment probes (`shell -lic '...'`) must exit like a plain command,
           not hang in an interactive session: run them as bash -c. */
        for (int i = 1; i < argc; i++) {
            const char *a = argv[i];
            bool is_c = strcmp(a, "-c") == 0;
            if (!is_c && a[0] == '-' && a[1] && a[1] != '-') {
                for (int j = 1; a[j]; j++) {
                    if (a[j] == 'c') { is_c = true; break; }
                }
            }
            if (is_c && i + 1 < argc) {
                static char *new_argv[4];
                new_argv[0] = argv[0];
                new_argv[1] = "-c";
                new_argv[2] = argv[i + 1];
                new_argv[3] = NULL;
                argv = new_argv;
                argc = 3;
                tool = "bash";
                break;
            }
        }
    }
    /* proot backend branch: a completed first-run setup stores `proot:<distro>`; the built-in
       Android backend stores `android`. Explicit terminal profiles can set
       `RSCODE_TERMINAL_BACKEND=termux` to force Termux for that session even while the default
       backend is one of those. */
    {
        const char *forced = getenv("RSCODE_TERMINAL_BACKEND");
        char backend[128];
        if ((!forced || strcmp(forced, "termux") != 0) && read_backend_line(backend, sizeof(backend))) {
            if (strcmp(backend, "android") == 0) {
                /* git, rg and fastfetch are real executables in the APK; the rest is refused. */
                int status = run_bundled_tool(tool, argv);
                if (status >= 0) return status;
                return run_in_android_shell(tool, strcmp(tool, "__terminal__") == 0, argc, argv);
            }
            if (strncmp(backend, "proot:", 6) == 0) {
                const char *distro = backend + 6;
                if (!valid_distro_id(distro)) {
                    fail("Invalid proot backend configuration: %s", backend);
                    return 127;
                }
                return run_proot_exec(argc, argv, tool, distro);
            }
        }
    }

    const char *public_root = getenv("RSCODE_TERMUX_PUBLIC");
    if (!public_root || !*public_root) public_root = DEFAULT_PUBLIC;
    const char *request_root = getenv("RSCODE_TERMUX_REQ");
    if (!request_root || !*request_root) {
        fail("RSCODE_TERMUX_REQ is not set; this build cannot reach Termux.");
        return 127;
    }

    char status_path[PATH_MAX_LEN];
    snprintf(status_path, sizeof(status_path), "%s/status", public_root);
    char status[2048];
    if (read_file(status_path, status, sizeof(status)) > 0 && strncmp(status, "error:", 6) == 0) {
        char *message = status + 6;
        while (*message == ' ') message++;
        char *newline = strchr(message, '\n');
        if (newline) *newline = '\0';
        fail("%s", message[0] ? message : "Termux cannot run commands for RSCode.");
        return 127;
    }

    char scratch_root[PATH_MAX_LEN];
    snprintf(scratch_root, sizeof(scratch_root), "%s/scratch", public_root);
    if (mkdirs(scratch_root) != 0) {
        fail("cannot create %s: %s", scratch_root, strerror(errno));
        return 127;
    }
    if (mkdirs(request_root) != 0) {
        fail("cannot create %s: %s", request_root, strerror(errno));
        return 127;
    }

    char rand_part[32];
    get_random_token(rand_part, 24);
    char token[64];
    snprintf(token, sizeof(token), "%d-%s", (int)getpid(), rand_part);

    char in_secret[64];
    get_random_token(in_secret, 32);

    char scratch[PATH_MAX_LEN];
    char request[PATH_MAX_LEN];
    char temp_request[PATH_MAX_LEN];
    snprintf(scratch, sizeof(scratch), "%s/%s", scratch_root, token);
    snprintf(request, sizeof(request), "%s/%s", request_root, token);
    snprintf(temp_request, sizeof(temp_request), "%s/.%s.tmp", request_root, token);
    if (mkdirs(scratch) != 0 || mkdirs(temp_request) != 0) {
        fail("cannot create the Termux request directory: %s", strerror(errno));
        return 127;
    }

    char in_path[PATH_MAX_LEN];
    char in_done_path[PATH_MAX_LEN];
    char out_path[PATH_MAX_LEN];
    char err_path[PATH_MAX_LEN];
    char exit_path[PATH_MAX_LEN];
    char started_path[PATH_MAX_LEN];
    char kill_path[PATH_MAX_LEN];
    char alive_path[PATH_MAX_LEN];
    char script_path[PATH_MAX_LEN];
    char size_path[PATH_MAX_LEN];
    char result_dir[PATH_MAX_LEN];
    char result_exit[PATH_MAX_LEN];
    char result_error[PATH_MAX_LEN];
    char broker_error[PATH_MAX_LEN];
    snprintf(in_path, sizeof(in_path), "%s/in_%s", scratch, in_secret);
    snprintf(in_done_path, sizeof(in_done_path), "%s/in_done_%s", scratch, in_secret);
    snprintf(out_path, sizeof(out_path), "%s/out", scratch);
    snprintf(err_path, sizeof(err_path), "%s/err", scratch);
    snprintf(exit_path, sizeof(exit_path), "%s/exit", scratch);
    snprintf(started_path, sizeof(started_path), "%s/started", scratch);
    snprintf(kill_path, sizeof(kill_path), "%s/kill", scratch);
    snprintf(alive_path, sizeof(alive_path), "%s/alive", scratch);
    snprintf(script_path, sizeof(script_path), "%s/run.sh", temp_request);
    snprintf(size_path, sizeof(size_path), "%s/size", scratch);
    snprintf(result_dir, sizeof(result_dir), "%s/result", scratch);
    snprintf(result_exit, sizeof(result_exit), "%s/exit_code", result_dir);
    snprintf(result_error, sizeof(result_error), "%s/err", result_dir);
    snprintf(broker_error, sizeof(broker_error), "%s/error", scratch);
    snprintf(g_kill_path, sizeof(g_kill_path), "%s", kill_path);
    snprintf(g_alive_path, sizeof(g_alive_path), "%s", alive_path);

    touch_file(in_path);
    touch_file(alive_path);
    mkdirs(result_dir);
    load_mounts(request_root);

    char raw_cwd[PATH_MAX_LEN];
    char cwd_buf[PATH_MAX_LEN];
    if (!getcwd(raw_cwd, sizeof(raw_cwd))) snprintf(raw_cwd, sizeof(raw_cwd), "%s", TERMUX_HOME);
    const char *cwd = translate_arg(raw_cwd, cwd_buf, sizeof(cwd_buf));
    /* Termux cannot enter the app's private storage: sessions and probes that start there
       (empty-window terminals, shell-environment resolution) run in the shared public root
       both apps can reach instead of Termux's home. */
    mkdirs(public_root);
    const char *workdir = path_is_shared(cwd) ? cwd : public_root;

    int columns = 80, lines = 24;
    struct winsize ws;
    memset(&ws, 0, sizeof(ws));
    if ((ioctl(STDIN_FILENO, TIOCGWINSZ, &ws) == 0 || ioctl(STDOUT_FILENO, TIOCGWINSZ, &ws) == 0)
        && ws.ws_col >= 2 && ws.ws_row >= 2 && ws.ws_col <= 1000 && ws.ws_row <= 1000) {
        columns = (int)ws.ws_col;
        lines = (int)ws.ws_row;
    } else {
        const char *size = getenv("RSCODE_TERMUX_SIZE");
        if (size) sscanf(size, "%dx%d", &columns, &lines);
    }
    if (columns < 2 || columns > 1000) columns = 80;
    if (lines < 2 || lines > 1000) lines = 24;
    snprintf(g_size_path, sizeof(g_size_path), "%s", size_path);
    {
        char init_size[32];
        int n = snprintf(init_size, sizeof(init_size), "%dx%d", columns, lines);
        if (n > 0) write_file(size_path, init_size, (size_t)n);
    }

    FILE *script = fopen(script_path, "w");
    if (!script) {
        fail("cannot write %s: %s", script_path, strerror(errno));
        return 127;
    }
    fprintf(script, "#!%s\n", TERMUX_BASH);
    fprintf(script, "# Generated by RSCode for one Termux invocation.\n");
    /* Termux's RUN_COMMAND does not always export HOME/PREFIX, and git, cargo and the
     * language servers all need them (git reads $HOME/.gitconfig, the servers need a
     * writable home). Default them to Termux's own locations. */
    fprintf(script, "export HOME=\"${HOME:-%s}\"\n", TERMUX_HOME);
    fprintf(script, "export PREFIX=\"${PREFIX:-/data/data/com.termux/files/usr}\"\n");
    fprintf(script, "rm -f ");
    shell_quote(script, script_path);
    fprintf(script, " 2>/dev/null\n");
    /* Run at most once, and never after the request gave up: the broker hands Termux a command
     * again when it did not start in time (a vendor blocker may have dropped the intent), so a
     * slow first delivery can arrive twice. mkdir is atomic; the first copy claims the request.
     * It has no -p on purpose: once the shim removed the scratch folder (the request ended) the
     * claim fails and a late copy exits. The broker marks a request that failed with scratch/error. */
    fprintf(script, "mkdir ");
    shell_quote(script, scratch);
    fprintf(script, "/claim 2>/dev/null || exit 0\n");
    fprintf(script, "[ -e ");
    shell_quote(script, broker_error);
    fprintf(script, " ] && exit 0\n");
    fprintf(script, "echo 1 > ");
    shell_quote(script, started_path);
    fprintf(script, "\nexport PATH=\"$PREFIX/bin:$HOME/.cargo/bin:$HOME/.local/bin:$HOME/.npm-global/bin:$PATH\"\n");
    /* A project folder in shared storage belongs to the editor app UID rather than Termux, and
     * Android FUSE synthesizes executable mode bits. Ignore safe.directory and core.filemode. */
    fprintf(script, "if [ -z \"${GIT_CONFIG_COUNT:-}\" ]; then\n");
    fprintf(script, "  export GIT_CONFIG_COUNT=2\n");
    fprintf(script, "  export GIT_CONFIG_KEY_0=safe.directory\n");
    fprintf(script, "  export GIT_CONFIG_VALUE_0='*'\n");
    fprintf(script, "  export GIT_CONFIG_KEY_1=core.filemode\n");
    fprintf(script, "  export GIT_CONFIG_VALUE_1=false\n");
    fprintf(script, "fi\n");
    for (char **entry = environ; entry && *entry; entry++) {
        if (strncmp(*entry, "RSCODE_TERMUX_", 14) == 0) continue;
        if (env_forwarded(*entry)) write_export(script, *entry);
    }
    if (workdir[0]) {
        fprintf(script, "cd ");
        shell_quote(script, workdir);
        fprintf(script, " 2>/dev/null || cd \"$HOME\"\n");
    } else {
        fprintf(script, "cd \"$HOME\"\n");
    }

    /* The stdin bridge: a FIFO inside Termux's own filesystem (shared storage has no named
     * pipes), fed from the shared file the shim appends to. Termux's temporary directory is
     * preferred: it is writable, private and always there. */
    fprintf(script, "fifo_dir=\"${PREFIX:-/data/data/com.termux/files/usr}/tmp\"\n");
    fprintf(script, "[ -d \"$fifo_dir\" ] || fifo_dir=\"$HOME\"\n");
    fprintf(script, "mkdir -p \"$fifo_dir\" 2>/dev/null\n");
    fprintf(script, "fifo=\"$fifo_dir/coiman-\"");
    shell_quote(script, token);
    fprintf(script, ".in\n");
    fprintf(script, "rm -f \"$fifo\"\n");
    fprintf(script, "if mkfifo \"$fifo\" 2>/dev/null; then\n");
    fprintf(script, "  (\n");
    fprintf(script, "    exec 3> \"$fifo\" || exit 0\n");
    fprintf(script, "    sent=0\n");
    fprintf(script, "    idle=0\n");
    fprintf(script, "    while :; do\n");
    fprintf(script, "      done_seen=0\n");
    fprintf(script, "      if [ -f ");
    shell_quote(script, in_done_path);
    fprintf(script, " ]; then done_seen=1; fi\n");
    fprintf(script, "      if [ -f ");
    shell_quote(script, in_path);
    fprintf(script, " ]; then\n");
    fprintf(script, "        size=$(stat -c %%s ");
    shell_quote(script, in_path);
    fprintf(script, " 2>/dev/null || wc -c < ");
    shell_quote(script, in_path);
    fprintf(script, " 2>/dev/null || echo 0)\n");
    fprintf(script, "        size=${size//[^0-9]/}\n");
    fprintf(script, "        if [ -n \"$size\" ] && [ \"$size\" -gt \"$sent\" ]; then\n");
    fprintf(script, "          tail -c +$((sent + 1)) ");
    shell_quote(script, in_path);
    fprintf(script, " 2>/dev/null | head -c $((size - sent)) >&3 2>/dev/null\n");
    fprintf(script, "          sent=$size\n");
    fprintf(script, "          idle=0\n");
    fprintf(script, "        else\n");
    fprintf(script, "          idle=$((idle + 1))\n");
    fprintf(script, "        fi\n");
    fprintf(script, "      fi\n");
    fprintf(script, "      if [ \"$done_seen\" -eq 1 ]; then break; fi\n");
    fprintf(script, "      if [ \"$idle\" -lt 25 ]; then sleep 0.02; else sleep 0.06; fi\n");
    fprintf(script, "    done\n");
    fprintf(script, "    exec 3>&-\n");
    fprintf(script, "  ) &\n");
    fprintf(script, "  feeder=$!\n");
    fprintf(script, "  stdin_source=\"$fifo\"\n");
    fprintf(script, "else\n");
    fprintf(script, "  echo ");
    shell_quote(script, "RSCode: Termux could not create its input pipe; the command runs without input.");
    fprintf(script, " > ");
    shell_quote(script, err_path);
    fprintf(script, "\n  feeder=''\n");
    fprintf(script, "  stdin_source=/dev/null\n");
    fprintf(script, "fi\n");
    bool is_terminal = (strcmp(tool, "__terminal__") == 0);
    const char *pty_env = getenv("RSCODE_TERMUX_PTY");
    bool use_pty = is_terminal || (pty_env && strcmp(pty_env, "1") == 0);

    /* The interactive shell or PTY task needs a pipe that stays open: with /dev/null it would read
     * end of file at once and exit cleanly before interactive input arrives. */
    if (use_pty) {
        fprintf(script, "if [ \"$stdin_source\" = /dev/null ]; then\n");
        fprintf(script, "  stdin_source=\"$fifo_dir/coiman-\"");
        shell_quote(script, token);
        fprintf(script, ".keep\n");
        fprintf(script, "  rm -f \"$stdin_source\"\n");
        fprintf(script, "  mkfifo \"$stdin_source\" 2>/dev/null && (sleep 86400 > \"$stdin_source\" &) || stdin_source=/dev/null\n");
        fprintf(script, "fi\n");
    }

    if (use_pty) {
        if (!is_terminal) {
            fprintf(script, "command -v ");
            shell_quote(script, tool);
            fprintf(script, " >/dev/null 2>&1 || { echo ");
            char missing[512];
            snprintf(
                missing,
                sizeof(missing),
                "RSCode: '%s' is not installed in Termux. Install it with: pkg install %s",
                tool,
                tool);
            shell_quote(script, missing);
            fprintf(script, " > ");
            shell_quote(script, err_path);
            fprintf(script, "; echo 127 > ");
            shell_quote(script, exit_path);
            fprintf(script, "; exit 127; }\n");
        }
        /* The remote pty is created by `script` at a fixed size. A watcher inside the session
         * reads the size the Rust side writes (the Android view can be resized, rotated or share
         * the screen with the keyboard) and resizes the pty with stty, so the shell and its
         * programs reflow, translate LF->CRLF (ONLCR) and receive SIGWINCH. */
        fprintf(script, "export COIMAN_SIZE_FILE=");
        shell_quote(script, size_path);
        fprintf(script, "\n");
        fprintf(script, "pty_script=\"$fifo_dir/coiman-\"");
        shell_quote(script, token);
        fprintf(script, ".pty.sh\n");
        fprintf(script, "cat > \"$pty_script\" <<'COIMAN_PTY_%s'\n", token);
        fprintf(script, "#!%s\n", TERMUX_BASH);
        fprintf(script, "stty rows %d cols %d 2>/dev/null\n", lines, columns);
        fprintf(
            script,
            "MY_TTY=$(tty 2>/dev/null); [ -c \"$MY_TTY\" ] || MY_TTY=/dev/tty\n"
            "last_s=\"\"\n"
            "(while :; do\n"
            "  if [ -f \"$COIMAN_SIZE_FILE\" ]; then\n"
            "    s=$(cat \"$COIMAN_SIZE_FILE\" 2>/dev/null)\n"
            "    if [ -n \"$s\" ] && [ \"$s\" != \"$last_s\" ]; then\n"
            "      last_s=\"$s\"\n"
            "      case \"$s\" in *x*)\n"
            "        stty -F \"$MY_TTY\" rows \"${s#*x}\" cols \"${s%%%%x*}\" 2>/dev/null || stty rows \"${s#*x}\" cols \"${s%%%%x*}\" < \"$MY_TTY\" 2>/dev/null\n"
            "        kill -WINCH $$ 2>/dev/null\n"
            "      ;; esac\n"
            "    fi\n"
            "  fi\n"
            "  sleep 0.1\n"
            "done) &\n");
        if (is_terminal) {
            fprintf(script, "exec bash -i\n");
        } else {
            fprintf(script, "exec ");
            shell_quote(script, tool);
            for (int i = 1; i < argc; i++) {
                char arg_buf[PATH_MAX_LEN];
                const char *arg = translate_arg(argv[i], arg_buf, sizeof(arg_buf));
                fputc(' ', script);
                shell_quote(script, arg);
            }
            fprintf(script, "\n");
        }
        fprintf(script, "COIMAN_PTY_%s\n", token);
        fprintf(script, "chmod 700 \"$pty_script\"\n");
        fprintf(script, "if command -v script >/dev/null 2>&1; then\n");
        fprintf(script, "  script -q -f -c \"$pty_script\" /dev/null < \"$stdin_source\" > ");
        shell_quote(script, out_path);
        fprintf(script, " 2>&1 &\n");
        fprintf(script, "else\n");
        fprintf(script, "  echo ");
        shell_quote(script, "RSCode: Termux is missing 'script'; run: pkg install util-linux");
        fprintf(script, " > ");
        shell_quote(script, err_path);
        fprintf(script, "\n  ");
        if (is_terminal) {
            fprintf(script, "bash -i");
        } else {
            shell_quote(script, tool);
            for (int i = 1; i < argc; i++) {
                char arg_buf[PATH_MAX_LEN];
                const char *arg = translate_arg(argv[i], arg_buf, sizeof(arg_buf));
                fputc(' ', script);
                shell_quote(script, arg);
            }
        }
        fprintf(script, " < \"$stdin_source\" >> ");
        shell_quote(script, out_path);
        fprintf(script, " 2>> ");
        shell_quote(script, err_path);
        fprintf(script, " &\n");
        fprintf(script, "fi\n");
    } else {
        fprintf(script, "command -v ");
        shell_quote(script, tool);
        fprintf(script, " >/dev/null 2>&1 || { echo ");
        char missing[512];
        snprintf(
            missing,
            sizeof(missing),
            "RSCode: '%s' is not installed in Termux. Install it with: pkg install %s",
            tool,
            tool);
        shell_quote(script, missing);
        fprintf(script, " > ");
        shell_quote(script, err_path);
        fprintf(script, "; echo 127 > ");
        shell_quote(script, exit_path);
        fprintf(script, "; exit 127; }\n");
        shell_quote(script, tool);
        for (int i = 1; i < argc; i++) {
            char arg_buf[PATH_MAX_LEN];
            const char *arg = translate_arg(argv[i], arg_buf, sizeof(arg_buf));
            fputc(' ', script);
            shell_quote(script, arg);
        }
        fprintf(script, " < \"$stdin_source\" > ");
        shell_quote(script, out_path);
        fprintf(script, " 2> ");
        shell_quote(script, err_path);
        fprintf(script, " &\n");
    }
    fprintf(script, "child=$!\n");
    fprintf(script, "(\n");
    fprintf(script, "  while :; do\n");
    fprintf(script, "    if [ -e ");
    shell_quote(script, kill_path);
    fprintf(script, " ]; then kill -TERM \"$child\" 2>/dev/null; break; fi\n");
    fprintf(script, "    now=$(date +%%s)\n");
    fprintf(script, "    beat=$(cat ");
    shell_quote(script, alive_path);
    fprintf(script, " 2>/dev/null || echo 0)\n");
    fprintf(script, "    beat=${beat//[^0-9]/}\n");
    fprintf(script, "    if [ -n \"$beat\" ] && [ $((now - beat)) -gt 300 ]; then kill -TERM \"$child\" 2>/dev/null; break; fi\n");
    fprintf(script, "    sleep 1\n");
    fprintf(script, "  done\n");
    fprintf(script, ") &\n");
    fprintf(script, "watchdog=$!\n");
    fprintf(script, "wait \"$child\"; rc=$?\n");
    fprintf(script, "kill \"$watchdog\" 2>/dev/null\n");
    fprintf(script, "[ -n \"$feeder\" ] && kill \"$feeder\" 2>/dev/null\n");
    fprintf(script, "rm -f \"$fifo\" ${pty_script:+\"$pty_script\"}\n");
    fprintf(script, "echo \"$rc\" > ");
    shell_quote(script, exit_path);
    fprintf(script, "\n");
    fclose(script);
    chmod(script_path, 0700);

    /* Publish the request atomically: the broker only sees complete directories. */
    char path[PATH_MAX_LEN];
    snprintf(path, sizeof(path), "%s/script", temp_request);
    if (write_file(path, script_path, strlen(script_path)) != 0) {
        fail("cannot write the Termux request: %s", strerror(errno));
        return 127;
    }
    snprintf(path, sizeof(path), "%s/workdir", temp_request);
    write_file(path, workdir, strlen(workdir));
    snprintf(path, sizeof(path), "%s/label", temp_request);
    char label[512];
    if (strcmp(tool, "__terminal__") == 0)
        snprintf(label, sizeof(label), "RSCode: terminal");
    else
        snprintf(label, sizeof(label), "RSCode: %s", tool);
    write_file(path, label, strlen(label));
    snprintf(path, sizeof(path), "%s/result", temp_request);
    write_file(path, result_dir, strlen(result_dir));
    snprintf(path, sizeof(path), "%s/scratch", temp_request);
    write_file(path, scratch, strlen(scratch));
    if (rename(temp_request, request) != 0) {
        fail("cannot publish the Termux request: %s", strerror(errno));
        return 127;
    }

    signal(SIGTERM, on_signal);
    signal(SIGINT, on_signal);
    signal(SIGHUP, on_signal);
    signal(SIGWINCH, on_winch);

    pthread_t input_thread;
    struct input_args input = { in_path, in_done_path };
    pthread_create(&input_thread, NULL, forward_stdin, &input);

    pthread_t out_thread, err_thread, beat_thread;
    struct tail_args out_args = { out_path, STDOUT_FILENO, exit_path, result_exit };
    struct tail_args err_args = { err_path, STDERR_FILENO, exit_path, result_exit };
    pthread_create(&out_thread, NULL, tail_file, &out_args);
    pthread_create(&err_thread, NULL, tail_file, &err_args);
    pthread_create(&beat_thread, NULL, heartbeat, NULL);

    long long timeout_ms = 45000;
    const char *timeout_env = getenv("RSCODE_TERMUX_START_TIMEOUT_MS");
    if (timeout_env) timeout_ms = strtoll(timeout_env, NULL, 10);
    if (timeout_ms < 5000) timeout_ms = 5000;
    long long deadline = now_ms() + timeout_ms;
    char claim_path[PATH_MAX_LEN];
    snprintf(claim_path, sizeof(claim_path), "%s/claim", scratch);
    bool claim_seen = false;

    int last_cols = columns, last_rows = lines;
    unsigned int winch_ticks = 0;
    int exit_code = -1;
    for (;;) {
        if (use_pty && (g_winch || (++winch_ticks % 10) == 0)) {
            g_winch = 0;
            sync_pty_size(&last_cols, &last_rows);
        }
        if (g_stop) {
            exit_code = 143;
            break;
        }
        if (file_exists(exit_path)) {
            exit_code = read_exit_code(exit_path);
            break;
        }
        if (file_exists(result_exit)) {
            exit_code = read_exit_code(result_exit);
            char message[2048];
            if (read_file(result_error, message, sizeof(message)) > 0 && strncmp(message, "-1", 2) != 0) {
                char *newline = strchr(message, '\n');
                if (newline) *newline = '\0';
                fail("%s", message);
            }
            break;
        }
        if (file_exists(broker_error)) {
            char message[2048];
            if (read_file(broker_error, message, sizeof(message)) > 0) fail("%s", message);
            exit_code = 126;
            break;
        }
        if (!file_exists(started_path) && now_ms() > deadline) {
            /* Give up by taking the claim ourselves, the same atomic step run.sh uses: if we win,
             * a copy that turns up later finds the claim taken and exits without running; if
             * Termux already holds it the command is starting and must not be reported failed. */
            if (!claim_seen) {
                if (mkdir(claim_path, 0700) == 0 || errno != EEXIST) {
                    fail(
                        "Termux did not start the command. Check that Termux is installed, that its "
                        "allow-external-apps setting is enabled, and that it has storage access "
                        "(run 'termux-setup-storage' in Termux).");
                    exit_code = 124;
                    break;
                }
                claim_seen = true;
                deadline = now_ms() + 30000;
            } else {
                /* Claimed, yet no start marker: run.sh writes it a moment after the claim, so
                 * something killed it in between. Stop any straggler and say so. */
                touch_file(kill_path);
                fail("Termux claimed the command but did not start it. Open Termux and try again.");
                exit_code = 124;
                break;
            }
        }
        sleep_ms(10);
    }
    if (exit_code < 0) exit_code = 1;
    g_remote_done = 1;
    touch_file(alive_path);

    pthread_join(out_thread, NULL);
    pthread_join(err_thread, NULL);
    /* The input and heartbeat threads are not joined: they only touch this process's own pipe
     * and files, and a thread blocked in read() dies with the process when main returns. bionic
     * does not provide pthread_cancel, so nothing is signalled to them. */

    /* The request directory belongs to this process: the broker read and deleted it before
     * starting Termux, and a copy left behind (Termux never started) must not run later. */
    remove_tree(request);
    /* The scratch tree is dead weight in shared storage once the command has ended. It is
     * renamed away before it is removed so its claim can never be taken again (every way out of
     * the loop above, including a signal or the give-up, ends here). */
    retire_scratch(scratch);
    return exit_code;
}
