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
 * Linux containers: when the user picks a container instead of Termux ("android.linuxEnvironment"
 * in the settings; the built-in android-environment extension writes <files>/rscode-environment
 * as "container <name>"), none of the above is used. The shim replaces itself with the bundled
 * proot (libproot.so beside this binary) running the program in <files>/containers/<name>/rootfs,
 * so stdin, stdout, stderr, the terminal's pty, signals and the exit status are the program's own.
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

static char g_kill_path[PATH_MAX_LEN];
static char g_alive_path[PATH_MAX_LEN];
static volatile sig_atomic_t g_stop = 0;
static volatile sig_atomic_t g_remote_done = 0;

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

/* ---- Linux containers (bundled proot) ------------------------------------------------------ */

static bool container_name_valid(const char *name) {
    if (!name[0] || strlen(name) > 64) return false;
    for (const char *p = name; *p; p++) {
        char c = *p;
        bool alnum = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9');
        if (!alnum && (p == name || (c != '.' && c != '_' && c != '-'))) return false;
    }
    return true;
}

/* The environment file beside the request root: "termux", or "container <name>". Read on every
 * start, so a new choice applies to the next terminal or tool without a restart. Returns false
 * for Termux (also when the file is missing or malformed). */
static bool read_container_choice(const char *files_dir, char *out, size_t capacity) {
    char path[PATH_MAX_LEN];
    snprintf(path, sizeof(path), "%s/rscode-environment", files_dir);
    char line[256];
    if (read_file(path, line, sizeof(line)) <= 0) return false;
    if (strncmp(line, "container", 9) != 0 || (line[9] != ' ' && line[9] != '\t')) return false;
    char *name = line + 9;
    while (*name == ' ' || *name == '\t') name++;
    size_t length = strcspn(name, " \t\r\n");
    if (length == 0 || length >= capacity) return false;
    name[length] = '\0';
    if (!container_name_valid(name)) return false;
    snprintf(out, capacity, "%s", name);
    return true;
}

/* "android": the built-in Android shell, no Linux environment at all. */
static bool read_android_choice(const char *files_dir) {
    char path[PATH_MAX_LEN];
    snprintf(path, sizeof(path), "%s/rscode-environment", files_dir);
    char line[256];
    if (read_file(path, line, sizeof(line)) <= 0) return false;
    return strncmp(line, "android", 7) == 0 && (line[7] == '\0' || strchr(" \t\r\n", line[7]));
}

static const char *container_install_hint(const char *container) {
    if (strcmp(container, "ubuntu") == 0 || strcmp(container, "debian") == 0) return "apt install";
    if (strcmp(container, "alpine") == 0) return "apk add";
    if (strcmp(container, "archlinux") == 0) return "pacman -S";
    if (strcmp(container, "fedora") == 0) return "dnf install";
    return NULL;
}

static bool is_directory(const char *path) {
    struct stat info;
    return stat(path, &info) == 0 && S_ISDIR(info.st_mode);
}

static bool has_prefix_dir(const char *path, const char *prefix) {
    size_t length = strlen(prefix);
    return strncmp(path, prefix, length) == 0 && (path[length] == '/' || path[length] == '\0');
}

/* The part of `path` below the app's data directory ("" for the directory itself, "/files/tmp"
 * for a folder in it), under whichever of its names `path` uses; NULL outside it. */
static const char *app_data_rest(const char *path, char aliases[][PATH_MAX_LEN], int count) {
    for (int i = 0; i < count; i++) {
        if (has_prefix_dir(path, aliases[i])) return path + strlen(aliases[i]);
    }
    return NULL;
}

/* The integrated terminal makes its pty raw for the Termux relay (Termux's own pty handles the
 * line discipline there). A program in a container reads this pty directly, so give it the
 * usual cooked settings: echo, line editing, Ctrl-C as SIGINT, CR/LF translation. */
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

/* A growing, NULL-terminated argv (a tool can take any number of arguments: `git add` with a
 * long path list). */
struct arg_list {
    char **items;
    int count;
    int capacity;
    bool overflow;
};

static void add_arg(struct arg_list *list, const char *format, ...) {
    if (list->overflow) return;
    if (list->count + 2 > list->capacity) {
        int capacity = list->capacity ? list->capacity * 2 : 128;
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

/* Language extensions run their interpreter by the path RSCode gave them: the launcher in
 * <files>/bin (python.defaultInterpreterPath). "Run Python File" types that path into the
 * terminal, where a container's shell cannot run the Android launcher ("not found"), and the
 * debugger starts the same way. The container sees these scripts at that path instead; each
 * runs the container's own interpreter, the project's .venv first. Returns 0 when `dir` holds
 * them. */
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
        char path[PATH_MAX_LEN];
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
 * <project>/.venv instead, one per project, kept with the container, under both names of shared
 * storage (/storage/emulated/0 and /sdcard). `bound` remembers the projects already bound. */
static void bind_project_venv(struct arg_list *list, const char *files_dir, const char *container,
                              const char *project, bool have_sdcard,
                              char bound[][PATH_MAX_LEN], int *bound_count) {
    if (!project || !project[0] || strchr(project, ':') || strchr(project, '\n')) return;
    char canonical[PATH_MAX_LEN];
    if (has_prefix_dir(project, "/sdcard")) {
        snprintf(canonical, sizeof(canonical), "/storage/emulated/0%s", project + strlen("/sdcard"));
    } else {
        snprintf(canonical, sizeof(canonical), "%s", project);
    }
    size_t length = strlen(canonical);
    while (length > 1 && canonical[length - 1] == '/') canonical[--length] = '\0';
    /* Only a project folder: never shared storage's own top folders. */
    if (!has_prefix_dir(canonical, "/storage") || strcmp(canonical, "/storage") == 0
        || strcmp(canonical, "/storage/emulated") == 0 || strcmp(canonical, "/storage/emulated/0") == 0
        || !is_directory(canonical)) {
        return;
    }
    for (int i = 0; i < *bound_count; i++) {
        if (strcmp(bound[i], canonical) == 0) return;
    }
    if (*bound_count >= MAX_VENV_BINDS) return;
    snprintf(bound[(*bound_count)++], PATH_MAX_LEN, "%s", canonical);
    uint64_t hash = 1469598103934665603ULL; /* FNV-1a of the project path */
    for (const char *c = canonical; *c; c++) hash = (hash ^ (unsigned char)*c) * 1099511628211ULL;
    char backing[PATH_MAX_LEN];
    snprintf(backing, sizeof(backing), "%s/containers/%s/venvs/%016llx", files_dir, container,
             (unsigned long long)hash);
    if (mkdirs(backing) != 0) return;
    add_arg(list, "-b");
    add_arg(list, "%s:%s/.venv", backing, canonical);
    if (have_sdcard && has_prefix_dir(canonical, "/storage/emulated/0")) {
        add_arg(list, "-b");
        add_arg(list, "%s:/sdcard%s/.venv", backing, canonical + strlen("/storage/emulated/0"));
    }
}

/* Runs the tool (or the interactive shell) in the container. Only returns on an error, with the
 * exit status to use; the message is already printed. */
static int run_in_container(
    const char *container, const char *files_dir, const char *tool, bool is_terminal, int argc, char **argv) {
    char rootfs[PATH_MAX_LEN];
    snprintf(rootfs, sizeof(rootfs), "%s/containers/%s/rootfs", files_dir, container);
    if (!is_directory(rootfs)) {
        fail("the Linux container '%s' is not installed. Install it with \"Android: Install Linux Container\" "
             "in the Command Palette, or pick another environment with \"Android: Select Linux Environment\".",
             container);
        return 127;
    }

    /* proot and its loader are bundled beside this shim, in the APK's native library directory
     * (the only app-owned place Android lets an app execute files from). */
    char self[PATH_MAX_LEN];
    ssize_t self_length = readlink("/proc/self/exe", self, sizeof(self) - 1);
    if (self_length <= 0) {
        fail("cannot find the bundled proot: %s", strerror(errno));
        return 127;
    }
    self[self_length] = '\0';
    char *slash = strrchr(self, '/');
    if (slash) *slash = '\0';
    char proot[PATH_MAX_LEN];
    char loader[PATH_MAX_LEN];
    snprintf(proot, sizeof(proot), "%s/libproot.so", self);
    snprintf(loader, sizeof(loader), "%s/libproot_loader.so", self);
    if (access(proot, X_OK) != 0 || access(loader, X_OK) != 0) {
        fail("this build of RSCode has no bundled proot, so Linux containers cannot run.");
        return 127;
    }

    /* The app's data directory (<data>/files is files_dir) and the package name in it. */
    char data_root[PATH_MAX_LEN];
    snprintf(data_root, sizeof(data_root), "%s", files_dir);
    slash = strrchr(data_root, '/');
    if (slash && slash != data_root) *slash = '\0';
    const char *package = strrchr(data_root, '/');
    package = package ? package + 1 : data_root;

    char proot_tmp[PATH_MAX_LEN];
    snprintf(proot_tmp, sizeof(proot_tmp), "%s/proot-tmp", files_dir);
    mkdirs(proot_tmp);
    setenv("PROOT_LOADER", loader, 1);
    setenv("PROOT_TMP_DIR", proot_tmp, 1);
    unsetenv("PROOT_LOADER_32");
    unsetenv("LD_PRELOAD");

    /* The app's data directory has several names: the one the app uses (/data/user/0/<pkg>),
     * its real path (getcwd() reports /data/data/<pkg>, which /data/user/0 links to on user 0)
     * and the other one of those two. A folder in it is bound under every name, so a path the
     * app hands to a tool works whichever name it uses. */
    char aliases[3][PATH_MAX_LEN];
    int alias_count = 0;
    {
        char real_root[PATH_MAX]; /* realpath() writes up to PATH_MAX bytes */
        const char *candidates[4] = { data_root, NULL, NULL, NULL };
        char user0[PATH_MAX_LEN];
        char legacy[PATH_MAX_LEN];
        if (realpath(data_root, real_root)) candidates[1] = real_root;
        snprintf(user0, sizeof(user0), "/data/user/0/%s", package);
        snprintf(legacy, sizeof(legacy), "/data/data/%s", package);
        if (has_prefix_dir(data_root, "/data/user/0") || has_prefix_dir(data_root, "/data/data")
            || (candidates[1] && (has_prefix_dir(candidates[1], "/data/user/0")
                                  || has_prefix_dir(candidates[1], "/data/data")))) {
            candidates[2] = user0;
            candidates[3] = legacy;
        }
        for (int i = 0; i < 4 && alias_count < 3; i++) {
            if (!candidates[i]) continue;
            bool seen = false;
            for (int j = 0; j < alias_count; j++) seen = seen || strcmp(aliases[j], candidates[i]) == 0;
            if (!seen) snprintf(aliases[alias_count++], PATH_MAX_LEN, "%s", candidates[i]);
        }
    }

    /* The working directory is kept when the container can see it at the same path (shared
     * storage, or the app's own data, which is bound only for a folder inside it, such as a
     * workspace kept in app storage); anything else starts in root's home. */
    char cwd[PATH_MAX_LEN];
    if (!getcwd(cwd, sizeof(cwd))) cwd[0] = '\0';
    bool have_storage = is_directory("/storage");
    bool have_sdcard = is_directory("/storage/emulated/0");
    /* getcwd() is canonical. A ':' would split proot's -b host:guest, and the data directory
     * itself (app settings, the request folder) is never bound, only a folder inside it. */
    const char *cwd_rest = cwd[0] && !strchr(cwd, ':') ? app_data_rest(cwd, aliases, alias_count) : NULL;
    if (cwd_rest && !*cwd_rest) cwd_rest = NULL;
    bool cwd_in_data = cwd_rest != NULL;
    /* Tools write temporary files by absolute path (Claude Code's Bash tool records the shell's
     * working directory in $TMPDIR/claude-*-cwd), so the app's TMPDIR is visible too. It is
     * canonicalised first: a "..", or a link inside app data, must not bind anything else. */
    char tmp_real[PATH_MAX];
    const char *env_tmp = getenv("TMPDIR");
    const char *app_tmp = env_tmp && *env_tmp && realpath(env_tmp, tmp_real) && is_directory(tmp_real)
        && !strchr(tmp_real, ':') ? tmp_real : NULL;
    const char *tmp_rest = app_tmp ? app_data_rest(app_tmp, aliases, alias_count) : NULL;
    if (tmp_rest && !*tmp_rest) tmp_rest = NULL;
    if (tmp_rest && cwd_rest && has_prefix_dir(tmp_rest, cwd_rest)) tmp_rest = NULL;
    /* Installed extensions (files/.rscode: their files and storage). Language tools hand the
     * interpreter scripts from there by absolute path: the Python extension's helpers and its
     * debugger (debugpy) run as `python3 <extension dir>/...` inside the container. */
    char ext_real[PATH_MAX];
    char ext_dir[PATH_MAX_LEN];
    snprintf(ext_dir, sizeof(ext_dir), "%s/.rscode", files_dir);
    const char *app_ext = realpath(ext_dir, ext_real) && is_directory(ext_real) && !strchr(ext_real, ':')
        ? ext_real : NULL;
    const char *ext_rest = app_ext ? app_data_rest(app_ext, aliases, alias_count) : NULL;
    if (ext_rest && !*ext_rest) ext_rest = NULL;
    if (ext_rest && cwd_rest && has_prefix_dir(ext_rest, cwd_rest)) ext_rest = NULL;
    bool cwd_visible = (have_storage && has_prefix_dir(cwd, "/storage"))
        || (have_sdcard && has_prefix_dir(cwd, "/sdcard")) || cwd_in_data;
    const char *workdir = cwd_visible ? cwd : "/root";

    struct arg_list list = { .items = NULL, .count = 0, .capacity = 0, .overflow = false };
    add_arg(&list, "%s", proot);
    add_arg(&list, "-0");                 /* fake root: package managers expect uid 0 */
    add_arg(&list, "--link2symlink");     /* Android denies hard links in app storage */
    add_arg(&list, "--kill-on-exit");
    add_arg(&list, "--sysvipc");
    add_arg(&list, "-r");
    add_arg(&list, "%s", rootfs);
    add_arg(&list, "-b");
    add_arg(&list, "/dev");
    add_arg(&list, "-b");
    add_arg(&list, "/proc");
    add_arg(&list, "-b");
    add_arg(&list, "/sys");
    /* The user's projects: shared storage, under both of its usual names. */
    if (have_storage) {
        add_arg(&list, "-b");
        add_arg(&list, "/storage");
    }
    if (have_sdcard) {
        add_arg(&list, "-b");
        add_arg(&list, "/storage/emulated/0:/sdcard");
    }
    /* A folder in the app's own storage (a workspace kept there, and the app's TMPDIR) is
     * visible under every name of the app's data directory; the rest of it is not. */
    const char *app_paths[3][2] = { { cwd, cwd_rest }, { app_tmp, tmp_rest }, { app_ext, ext_rest } };
    for (int p = 0; p < 3; p++) {
        if (!app_paths[p][1]) continue;
        for (int a = 0; a < alias_count; a++) {
            add_arg(&list, "-b");
            add_arg(&list, "%s:%s%s", app_paths[p][0], aliases[a], app_paths[p][1]);
        }
    }
    /* <files>/bin under every name of the data directory: the container's own interpreters by
     * the launcher paths extensions use (write_container_launchers). files_dir is
     * <data_root>/files, so the part after data_root is "/files". */
    char launchers[PATH_MAX_LEN];
    snprintf(launchers, sizeof(launchers), "%s/containers/%s/launchers", files_dir, container);
    if (strlen(files_dir) > strlen(data_root) && !strchr(files_dir, ':')
        && write_container_launchers(launchers) == 0) {
        const char *files_rest = files_dir + strlen(data_root);
        for (int a = 0; a < alias_count; a++) {
            add_arg(&list, "-b");
            add_arg(&list, "%s:%s%s/bin", launchers, aliases[a], files_rest);
        }
    }
    /* Working `.venv` folders for projects in shared storage (bind_project_venv): the working
     * directory, and the folders open in the workspace (the android-environment extension
     * lists them, one per line), so a terminal that starts elsewhere and cds into the project
     * gets one too. */
    static char venv_bound[MAX_VENV_BINDS][PATH_MAX_LEN];
    int venv_bound_count = 0;
    if (cwd_visible && !cwd_in_data) {
        bind_project_venv(&list, files_dir, container, cwd, have_sdcard, venv_bound, &venv_bound_count);
    }
    const char *workspace = getenv("RSCODE_WORKSPACE_FOLDERS");
    if (workspace && *workspace) {
        char *folders = strdup(workspace);
        char *save = NULL;
        for (char *folder = folders ? strtok_r(folders, "\n", &save) : NULL; folder;
             folder = strtok_r(NULL, "\n", &save)) {
            bind_project_venv(&list, files_dir, container, folder, have_sdcard, venv_bound, &venv_bound_count);
        }
        free(folders);
    }
    /* The app keeps resolver settings for the current network up to date. */
    char resolv[PATH_MAX_LEN];
    char hosts[PATH_MAX_LEN];
    snprintf(resolv, sizeof(resolv), "%s/glib/etc/resolv.conf", data_root);
    snprintf(hosts, sizeof(hosts), "%s/glib/etc/hosts", data_root);
    if (file_exists(resolv)) {
        add_arg(&list, "-b");
        add_arg(&list, "%s:/etc/resolv.conf", resolv);
    }
    if (file_exists(hosts)) {
        add_arg(&list, "-b");
        add_arg(&list, "%s:/etc/hosts", hosts);
    }
    add_arg(&list, "-w");
    add_arg(&list, "%s", workdir);

    /* A clean environment, as a login would give: the app's own variables (Android paths, the
     * Termux bridge, the Node preload) mean nothing inside the container. */
    add_arg(&list, "/usr/bin/env");
    add_arg(&list, "-i");
    add_arg(&list, "HOME=/root");
    add_arg(&list, "USER=root");
    add_arg(&list, "LOGNAME=root");
    add_arg(&list, "LANG=C.UTF-8");
    add_arg(&list, "TMPDIR=/tmp");
    add_arg(&list, "PATH=/root/.cargo/bin:/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin");
    const char *term = getenv("TERM");
    add_arg(&list, "TERM=%s", term && *term ? term : "xterm-256color");
    add_arg(&list, "RSCODE_CONTAINER=%s", container);
    /* Project folders in shared storage belong to the app, not to the container's root. */
    if (!getenv("GIT_CONFIG_COUNT")) {
        add_arg(&list, "GIT_CONFIG_COUNT=2");
        add_arg(&list, "GIT_CONFIG_KEY_0=safe.directory");
        add_arg(&list, "GIT_CONFIG_VALUE_0=*");
        add_arg(&list, "GIT_CONFIG_KEY_1=core.filemode");
        add_arg(&list, "GIT_CONFIG_VALUE_1=false");
    }
    for (char **entry = environ; entry && *entry; entry++) {
        if (strncmp(*entry, "RSCODE_", 7) == 0 || strncmp(*entry, "TERM=", 5) == 0) continue;
        if (env_forwarded(*entry) && strchr(*entry, '=')) add_arg(&list, "%s", *entry);
    }

    add_arg(&list, "/bin/sh");
    add_arg(&list, "-c");
    /* Programs started from a project use its virtual environment, as an activated shell would:
     * the Python extension, pip and agents' commands then get the project's packages. */
    static const char venv_first[] =
        "if [ -x \"$PWD/.venv/bin/python\" ]; then VIRTUAL_ENV=\"$PWD/.venv\"; "
        "PATH=\"$VIRTUAL_ENV/bin:$PATH\"; export VIRTUAL_ENV PATH; fi; ";
    if (is_terminal) {
        add_arg(&list, "if command -v bash >/dev/null 2>&1; then exec bash -l; fi; exec sh -l");
        add_arg(&list, "sh");
    } else if (strcmp(tool, "bash") == 0) {
        /* Shell probes (`bash -c ...`) still work where the image has only sh (Alpine). */
        add_arg(&list, "%scommand -v bash >/dev/null 2>&1 || exec sh \"$@\"; exec bash \"$@\"", venv_first);
        add_arg(&list, "bash");
    } else {
        const char *hint = container_install_hint(container);
        char install[256] = "";
        bool python = strncmp(tool, "python", 6) == 0 || strncmp(tool, "pip", 3) == 0;
        if (hint && python && strncmp(hint, "apt", 3) == 0) {
            /* Debian and Ubuntu split venv and pip out of python3. */
            snprintf(install, sizeof(install), " Install it there with: %s python3 python3-venv python3-pip", hint);
        } else if (hint && python && strcmp(container, "alpine") == 0) {
            snprintf(install, sizeof(install), " Install it there with: %s python3 py3-pip", hint);
        } else if (hint && python && strcmp(container, "archlinux") == 0) {
            snprintf(install, sizeof(install), " Install it there with: %s python python-pip", hint);
        } else if (hint) {
            snprintf(install, sizeof(install), " Install it there with: %s $0", hint);
        }
        add_arg(&list,
            "%scommand -v \"$0\" >/dev/null 2>&1 || { echo \"RSCode: '$0' is not installed in the %s container.%s\" >&2; exit 127; }; exec \"$0\" \"$@\"",
            venv_first, container, install);
        add_arg(&list, "%s", tool);
    }
    for (int i = 1; i < argc; i++) add_arg(&list, "%s", argv[i]);
    if (list.overflow) {
        fail("too many arguments for the Linux container.");
        return 126;
    }

    if (is_terminal) make_terminal_cooked(STDIN_FILENO);
    execv(proot, list.items);
    fail("cannot start proot for the '%s' container: %s", container, strerror(errno));
    return 126;
}

#define ANDROID_SHELL "/system/bin/sh"

/* The built-in tools ship as real executables beside this shim (libtool_<name>.so); they run
 * the same in every environment, without Termux or proot. */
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

/* Replaces this process with a built-in tool. Returns only when it is not in this build (the
 * caller then routes the name to the chosen environment) or cannot start. */
static int run_bundled_tool(const char *tool, int argc, char **argv) {
    (void)argc;
    const char *library = bundled_tool_library(tool);
    if (!library) return -1;
    char self[PATH_MAX];
    ssize_t length = readlink("/proc/self/exe", self, sizeof(self) - 1);
    if (length <= 0) return -1;
    self[length] = '\0';
    char *slash = strrchr(self, '/');
    if (!slash) return -1;
    *slash = '\0';
    char binary[PATH_MAX_LEN];
    snprintf(binary, sizeof(binary), "%s/%s", self, library);
    if (!file_exists(binary)) return -1;
#ifdef __ANDROID__
    /* fastfetch's official Android build decodes images with AImageDecoder (Android 11). */
    if (strcmp(tool, "fastfetch") == 0 && android_get_device_api_level() < 30) {
        fail("the built-in fastfetch needs Android 11 or newer.");
        return 127;
    }
#endif

    if (strcmp(tool, "git") == 0) {
        /* git's helpers, templates and CA bundle: RuntimeAssets extracts them to files/git. */
        const char *request_root = getenv("RSCODE_TERMUX_REQ");
        char files_dir[PATH_MAX_LEN] = "";
        if (request_root && *request_root) {
            snprintf(files_dir, sizeof(files_dir), "%s", request_root);
            char *end = strrchr(files_dir, '/');
            if (end && end != files_dir) *end = '\0';
            else files_dir[0] = '\0';
        }
        if (files_dir[0]) {
            char path[PATH_MAX_LEN];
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

/* No Linux environment (the "android" choice, or Termux chosen but not usable): the terminal is
 * Android's own shell (mksh), `bash -c ...` runs there too, and anything else is refused with a
 * message. git, rg and fastfetch never reach this shim: they are real binaries in the APK. */
static int run_in_android_shell(const char *tool, bool is_terminal, int argc, char **argv,
                                const char *note) {
    if (is_terminal) {
        make_terminal_cooked(STDIN_FILENO);
        if (note && *note) {
            fprintf(stderr, "RSCode: %s\r\nThis terminal runs Android's shell; git, rg and fastfetch "
                "work here. Choose an environment with \"Android: Select Linux Environment\".\r\n\r\n",
                note);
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
         "fastfetch; choose Termux or a Linux container with \"Android: Select Linux Environment\".",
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
        /* SHELL is files/bin/bash (this shim). Started on a terminal with no command (at most
         * login/interactive flags), it is the integrated terminal's interactive shell. The
         * terminal's shell integration adds `--init-file <app script>`: a path in the app's
         * private storage that neither Termux nor a container can read, so it is dropped. */
        if (strcmp(tool, "bash") == 0 && isatty(STDIN_FILENO)) {
            bool interactive = true;
            for (int i = 1; i < argc && interactive; i++) {
                const char *a = argv[i];
                if ((strcmp(a, "--init-file") == 0 || strcmp(a, "--rcfile") == 0) && i + 1 < argc) {
                    i++;
                    continue;
                }
                interactive = strcmp(a, "-l") == 0 || strcmp(a, "-i") == 0 || strcmp(a, "--login") == 0
                    || strcmp(a, "-il") == 0 || strcmp(a, "-li") == 0;
            }
            if (interactive) {
                tool = "__terminal__";
                argc = 1;
            }
        }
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
    /* git, rg and fastfetch are built in: the same binaries in every environment. */
    {
        int status = run_bundled_tool(tool, argc, argv);
        if (status >= 0) return status;
    }

    const char *public_root = getenv("RSCODE_TERMUX_PUBLIC");
    if (!public_root || !*public_root) public_root = DEFAULT_PUBLIC;
    const char *request_root = getenv("RSCODE_TERMUX_REQ");
    if (!request_root || !*request_root) {
        fail("RSCODE_TERMUX_REQ is not set; this build cannot reach Termux.");
        return 127;
    }

    /* A Linux container chosen instead of Termux: run there, without the Termux bridge. */
    {
        char files_dir[PATH_MAX_LEN];
        snprintf(files_dir, sizeof(files_dir), "%s", request_root);
        char *slash = strrchr(files_dir, '/');
        char container[128];
        if (slash && slash != files_dir) {
            *slash = '\0';
            if (read_container_choice(files_dir, container, sizeof(container))) {
                return run_in_container(
                    container, files_dir, tool, strcmp(tool, "__terminal__") == 0, argc, argv);
            }
            if (read_android_choice(files_dir)) {
                return run_in_android_shell(tool, strcmp(tool, "__terminal__") == 0, argc, argv, NULL);
            }
        }
    }

    char status_path[PATH_MAX_LEN];
    snprintf(status_path, sizeof(status_path), "%s/status", public_root);
    char status[2048];
    if (read_file(status_path, status, sizeof(status)) > 0 && strncmp(status, "error:", 6) == 0) {
        char *message = status + 6;
        while (*message == ' ') message++;
        char *newline = strchr(message, '\n');
        if (newline) *newline = '\0';
        if (!message[0]) message = "Termux cannot run commands for RSCode.";
        /* A terminal is always available: without a usable Termux it opens Android's shell. */
        if (strcmp(tool, "__terminal__") == 0) {
            return run_in_android_shell(tool, true, argc, argv, message);
        }
        fail("%s", message);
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
    const char *size = getenv("RSCODE_TERMUX_SIZE");
    if (size) {
        sscanf(size, "%dx%d", &columns, &lines);
        write_file(size_path, size, strlen(size));
    }
    if (columns < 2 || columns > 1000) columns = 80;
    if (lines < 2 || lines > 1000) lines = 24;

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
     * The broker (or the shim, which removes the scratch folder) marks a request that failed. */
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
    /* In the subshell $$ is still the invocation script: stop with it. */
    fprintf(script, "      kill -0 $$ 2>/dev/null || break\n");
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
    /* The feeder blocks opening the FIFO until a reader opens it. An early exit (a tool that is
     * not installed) never opens it: without this the feeder waits in Termux forever. */
    fprintf(script, "trap '[ -n \"$feeder\" ] && kill \"$feeder\" 2>/dev/null; rm -f \"$fifo\"' EXIT\n");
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
            /* $$ becomes the program below (exec keeps the pid): the watcher ends with it
             * instead of polling in Termux for ever. */
            "(while kill -0 $$ 2>/dev/null; do\n"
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

    int exit_code = -1;
    for (;;) {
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
            fail(
                "Termux did not start the command. Check that Termux is installed, that its "
                "allow-external-apps setting is enabled, and that it has storage access "
                "(run 'termux-setup-storage' in Termux).");
            exit_code = 124;
            break;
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
    /* The scratch tree is dead weight in shared storage once the command has ended. A short pause
     * lets the service finish closing its own files. */
    sleep_ms(200);
    remove_tree(scratch);
    return exit_code;
}
