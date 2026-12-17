/*
 * ptyrun.c - run a program under a pseudo-terminal while relaying its I/O
 * over plain pipes.
 *
 * Android has no `script`. When the built-in Android shell backend is asked for
 * a terminal over plain pipes (no tty on stdin), termux_shim runs the shell
 * through this helper: ptyrun allocates a pty with forkpty(), starts the program
 * in it, and copies bytes between the pty master and our stdin/stdout. The
 * program then sees a real terminal (isatty, line discipline, colours, job
 * control, Ctrl-C), while the caller still talks to ordinary pipes. The shim
 * finds this file as libptyrun.so beside itself in the APK's native library
 * directory.
 *
 * Window size comes from the COLUMNS/LINES environment (or --cols/--rows).
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pty.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>

static int write_all(int fd, const char *buf, size_t len) {
    while (len > 0) {
        ssize_t n = write(fd, buf, len);
        if (n > 0) {
            buf += n;
            len -= (size_t)n;
        } else if (n < 0 && errno == EINTR) {
            continue;
        } else if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            struct pollfd p = { .fd = fd, .events = POLLOUT };
            if (poll(&p, 1, 100) <= 0 && errno != EINTR) {
                return -1;
            }
        } else {
            return -1;
        }
    }
    return 0;
}

int main(int argc, char **argv) {
    int cols = 80;
    int rows = 24;
    const char *env_cols = getenv("COLUMNS");
    const char *env_rows = getenv("LINES");
    if (env_cols != NULL) {
        int v = atoi(env_cols);
        if (v > 0 && v < 10000) cols = v;
    }
    if (env_rows != NULL) {
        int v = atoi(env_rows);
        if (v > 0 && v < 10000) rows = v;
    }

    int argi = 1;
    while (argi < argc && argv[argi][0] == '-') {
        if (strcmp(argv[argi], "--cols") == 0 && argi + 1 < argc) {
            int v = atoi(argv[argi + 1]);
            if (v > 0 && v < 10000) cols = v;
            argi += 2;
        } else if (strcmp(argv[argi], "--rows") == 0 && argi + 1 < argc) {
            int v = atoi(argv[argi + 1]);
            if (v > 0 && v < 10000) rows = v;
            argi += 2;
        } else if (strcmp(argv[argi], "--") == 0) {
            argi++;
            break;
        } else {
            break;
        }
    }
    if (argi >= argc) {
        fprintf(stderr, "usage: pty-run [--cols N] [--rows N] program [args...]\n");
        return 2;
    }

    signal(SIGPIPE, SIG_IGN);

    /*
     * Optional resize channel: when PTYRUN_CONTROL=1 the caller passes
     * a control pipe on fd 3. Each line "COLS ROWS\n" updates the pty window
     * size; the line discipline sends SIGWINCH to the foreground process group.
     */
    int control_open = 0;
    const char *control_env = getenv("PTYRUN_CONTROL");
    if (control_env != NULL && strcmp(control_env, "1") == 0 && fcntl(3, F_GETFL) >= 0) {
        control_open = 1;
    }

    struct winsize ws;
    memset(&ws, 0, sizeof ws);
    ws.ws_col = (unsigned short)cols;
    ws.ws_row = (unsigned short)rows;

    int master = -1;
    pid_t pid = forkpty(&master, NULL, NULL, &ws);
    if (pid < 0) {
        fprintf(stderr, "pty-run: forkpty: %s\n", strerror(errno));
        return 127;
    }
    if (pid == 0) {
        execvp(argv[argi], &argv[argi]);
        fprintf(stderr, "pty-run: cannot run %s: %s\n", argv[argi], strerror(errno));
        _exit(127);
    }

    int flags = fcntl(master, F_GETFL, 0);
    if (flags >= 0) {
        fcntl(master, F_SETFL, flags | O_NONBLOCK);
    }

    int stdin_open = 1;
    int status = 0;
    int have_status = 0;
    int master_eof = 0;
    char buf[16384];
    char control_buf[128];
    size_t control_len = 0;

    while (!have_status) {
        struct pollfd fds[3];
        nfds_t nfds = 0;
        int master_slot = -1;
        int stdin_slot = -1;
        int control_slot = -1;
        if (!master_eof) {
            master_slot = (int)nfds;
            fds[nfds].fd = master;
            fds[nfds].events = POLLIN;
            fds[nfds].revents = 0;
            nfds++;
        }
        if (stdin_open) {
            stdin_slot = (int)nfds;
            fds[nfds].fd = 0;
            fds[nfds].events = POLLIN;
            fds[nfds].revents = 0;
            nfds++;
        }
        if (control_open) {
            control_slot = (int)nfds;
            fds[nfds].fd = 3;
            fds[nfds].events = POLLIN;
            fds[nfds].revents = 0;
            nfds++;
        }

        int pr = poll(fds, nfds, nfds == 0 ? 20 : 50);
        if (pr < 0 && errno != EINTR) {
            break;
        }

        if (pr > 0 && master_slot >= 0 && (fds[master_slot].revents & (POLLIN | POLLHUP | POLLERR))) {
            for (;;) {
                ssize_t n = read(master, buf, sizeof buf);
                if (n > 0) {
                    if (write_all(1, buf, (size_t)n) < 0) {
                        master_eof = 1;
                        break;
                    }
                    continue;
                }
                if (n < 0 && errno == EINTR) {
                    continue;
                }
                if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
                    break;
                }
                master_eof = 1;
                break;
            }
        }
        if (pr > 0 && stdin_slot >= 0 && (fds[stdin_slot].revents & (POLLIN | POLLHUP | POLLERR))) {
            ssize_t n = read(0, buf, sizeof buf);
            if (n > 0) {
                if (write_all(master, buf, (size_t)n) < 0) {
                    stdin_open = 0;
                }
            } else if (n == 0) {
                stdin_open = 0;
            } else if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
                stdin_open = 0;
            }
        }
        if (pr > 0 && control_slot >= 0 && (fds[control_slot].revents & (POLLIN | POLLHUP | POLLERR))) {
            ssize_t n = read(3, control_buf + control_len, sizeof control_buf - 1 - control_len);
            if (n > 0) {
                control_len += (size_t)n;
                control_buf[control_len] = '\0';
                char *line = control_buf;
                char *nl;
                while ((nl = strchr(line, '\n')) != NULL) {
                    *nl = '\0';
                    int new_cols = 0;
                    int new_rows = 0;
                    if (sscanf(line, "%d %d", &new_cols, &new_rows) == 2
                        && new_cols > 0 && new_cols < 10000
                        && new_rows > 0 && new_rows < 10000) {
                        struct winsize updated;
                        memset(&updated, 0, sizeof updated);
                        updated.ws_col = (unsigned short)new_cols;
                        updated.ws_row = (unsigned short)new_rows;
                        ioctl(master, TIOCSWINSZ, &updated);
                    }
                    line = nl + 1;
                }
                size_t consumed = (size_t)(line - control_buf);
                if (consumed > 0) {
                    control_len -= consumed;
                    memmove(control_buf, line, control_len);
                }
            } else if (n == 0) {
                control_open = 0;
            } else if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
                control_open = 0;
            }
        }

        pid_t w = waitpid(pid, &status, WNOHANG);
        if (w == pid) {
            have_status = 1;
        }
    }

    if (!have_status) {
        waitpid(pid, &status, 0);
    }

    /* Drain whatever the child wrote before exiting. */
    for (;;) {
        ssize_t n = read(master, buf, sizeof buf);
        if (n > 0) {
            if (write_all(1, buf, (size_t)n) < 0) {
                break;
            }
            continue;
        }
        if (n < 0 && errno == EINTR) {
            continue;
        }
        break;
    }
    close(master);

    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    if (WIFSIGNALED(status)) {
        return 128 + WTERMSIG(status);
    }
    return 0;
}
