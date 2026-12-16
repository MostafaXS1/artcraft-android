/*
 * Claude Code launcher for Android.
 *
 * The Open VSX Claude Code extension ships a Linux arm64 glibc binary under
 * resources/native-binary/claude. Android cannot execute that file from app
 * data (W^X) and has no /lib/ld-linux-aarch64.so.1, so the adapter ships the
 * binary plus Termux's glibc runtime in the APK's native library directory
 * (the only executable place for an app) and points the extension's
 * claudeCode.claudeProcessWrapper setting at this program.
 *
 * The extension invokes this launcher with the bundled claude path as the
 * first argument when present; drop it and run libclaude_cli.so through the
 * bundled glibc loader with the symlinked runtime directory.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define PATH_LIMIT 4096

int main(int argc, char **argv) {
    char exe[PATH_LIMIT];
    ssize_t length = readlink("/proc/self/exe", exe, sizeof(exe) - 1);
    if (length <= 0) {
        perror("claude-launcher: readlink /proc/self/exe");
        return 127;
    }
    exe[length] = '\0';
    char *slash = strrchr(exe, '/');
    if (slash == NULL) {
        fprintf(stderr, "claude-launcher: cannot resolve library directory\n");
        return 127;
    }
    *slash = '\0';

    char loader[PATH_LIMIT];
    char claude[PATH_LIMIT];
    if (snprintf(loader, sizeof(loader), "%s/libglibc_ld.so", exe) >= (int)sizeof(loader)
        || snprintf(claude, sizeof(claude), "%s/libclaude_cli.so", exe) >= (int)sizeof(claude)) {
        fprintf(stderr, "claude-launcher: native library path is too long\n");
        return 127;
    }

    const char *libs = getenv("RSCODE_GLIBC_LIBS");
    if (libs == NULL || libs[0] == '\0') {
        fprintf(stderr, "claude-launcher: RSCODE_GLIBC_LIBS is not set\n");
        return 127;
    }

    /* The wrapper contract prepends the bundled claude path when there is one. */
    int start = 1;
    if (argc > 1) {
        const char *first = argv[1];
        size_t first_length = strlen(first);
        if (strstr(first, "native-binary") != NULL
            || (first_length >= 7 && strcmp(first + first_length - 7, "/claude") == 0)) {
            start = 2;
        }
    }

    char **args = calloc((size_t)(argc - start) + 6, sizeof(char *));
    if (args == NULL) {
        fprintf(stderr, "claude-launcher: out of memory\n");
        return 127;
    }
    int out = 0;
    args[out++] = loader;
    args[out++] = "--library-path";
    args[out++] = (char *)libs;
    args[out++] = claude;
    for (int i = start; i < argc; i++) {
        args[out++] = argv[i];
    }
    args[out] = NULL;

    execv(loader, args);
    perror("claude-launcher: execv glibc loader");
    return 127;
}
