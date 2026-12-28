package com.anything.rscode;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;

import java.io.BufferedInputStream;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Downloads and installs a self-contained proot Linux container inside the app's private
 * storage. The proot executable, its loader, talloc, libandroid-shmem, xz and liblzma are
 * packaged as APK native libraries; rootfs images come from pinned proot-distro releases and
 * are verified against their SHA-256 digests before a pure-Java tar extractor unpacks them.
 */
final class RSCodeProotInstaller {
    interface LineSink {
        void onLine(String line);
    }

    static final class Distro {
        final String id;
        final String name;
        final String badge;
        final String tagline;
        final String description;
        final String sizeLabel;
        final int accent;
        final long downloadSize;
        final String url;
        final String sha256;
        final String installScript;

        Distro(String id, String name, String badge, String tagline, String description,
               String sizeLabel, int accent, long downloadSize, String url, String sha256,
               String installScript) {
            this.id = id;
            this.name = name;
            this.badge = badge;
            this.tagline = tagline;
            this.description = description;
            this.sizeLabel = sizeLabel;
            this.accent = accent;
            this.downloadSize = downloadSize;
            this.url = url;
            this.sha256 = sha256;
            this.installScript = installScript;
        }
    }

    static final Distro[] DISTROS = {
        new Distro(
            "debian", "Debian", "D",
            "Stable • apt • 35 MB base",
            "Rock-solid and familiar. A great default for most development work.",
            "~35 MB",
            0xFFA80030, 35409704L,
            "https://github.com/termux/proot-distro/releases/download/v4.29.0/debian-trixie-aarch64-pd-v4.29.0.tar.xz",
            "3834a11cbc6496935760bdc20cca7e2c25724d0cd8f5e4926da8fd5ca1857918",
            "set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq --no-install-recommends git curl ca-certificates wget less nano unzip zip xz-utils ripgrep python3 python3-pip python3-venv nodejs npm sudo passwd"
        ),
        new Distro(
            "ubuntu", "Ubuntu", "U",
            "Popular • apt • 58 MB base",
            "Widely used Debian-based distribution with broad package availability and familiar tooling.",
            "~58 MB",
            0xFFE95420, 57831960L,
            "https://github.com/termux/proot-distro/releases/download/v4.30.1/ubuntu-questing-aarch64-pd-v4.30.1.tar.xz",
            "5ab35b90cd9a9f180656261ba400a135c4c01c2da4b74522118342f985c2d328",
            "set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq --no-install-recommends git curl ca-certificates wget less nano unzip zip xz-utils ripgrep python3 python3-pip python3-venv nodejs npm sudo passwd; apt-get clean; rm -rf /var/lib/apt/lists/*"
        ),
        new Distro(
            "fedora", "Fedora", "F",
            "Modern • dnf • 38 MB base",
            "Fresh RPM-based packages and recent toolchains for modern workflows.",
            "~38 MB",
            0xFF3C6EB4, 38525452L,
            "https://github.com/termux/proot-distro/releases/download/v4.31.0/fedora-aarch64-pd-v4.31.0.tar.xz",
            "e3c0aca71572ed343a29c6f41c6150583bf840f903047bb97b1ec45cefe95865",
            "set -e; dnf -y --setopt=install_weak_deps=False install git curl ca-certificates wget less nano unzip zip xz ripgrep python3 python3-pip nodejs npm sudo shadow-utils"
        ),
        new Distro(
            "alpine", "Alpine", "A",
            "Tiny & fast • apk • 3 MB base",
            "Minimal musl-based container that downloads quickly and stays light.",
            "~3 MB",
            0xFF0F6FA8, 3439136L,
            "https://github.com/termux/proot-distro/releases/download/v4.30.1/alpine-aarch64-pd-v4.30.1.tar.xz",
            "bb23e51cd5b5ae56bf946a34992876902de1bb2ecc0f639d59c702c6371adc62",
            "set -e; apk update; apk add --no-cache git curl ca-certificates wget less nano unzip zip xz ripgrep python3 py3-pip nodejs npm bash sudo shadow gcompat"
        ),
        new Distro(
            "arch", "Arch Linux", "A",
            "Rolling release • pacman • 164 MB base",
            "Cutting-edge rolling packages with a larger one-time base download.",
            "~164 MB",
            0xFF1793D1, 163892644L,
            "https://github.com/termux/proot-distro/releases/download/v4.34.2/archlinux-aarch64-pd-v4.34.2.tar.xz",
            "dabc2382ddcb725969cf7b9e2f3b102ec862ea6e0294198a30c71e9a4b837f81",
            "set -e; pacman-key --init; pacman-key --populate archlinuxarm || true; pacman -Sy --noconfirm --needed git curl ca-certificates wget less nano unzip zip xz ripgrep python python-pip nodejs npm sudo shadow"
        ),
        new Distro(
            "manjaro", "Manjaro", "M",
            "Arch-based • pacman • 140 MB base",
            "User-friendly Arch-derived rolling release with Manjaro ARM packages and tooling.",
            "~140 MB",
            0xFF35BFA4, 140599100L,
            "https://github.com/termux/proot-distro/releases/download/v4.34.2/manjaro-aarch64-pd-v4.34.2.tar.xz",
            "9778ecfc6efb623a20b441b901da433d5703d570546245ee8179dcede2921544",
            "set -e; pacman-key --init; pacman-key --populate manjaro || true; pacman-key --populate archlinuxarm || true; pacman -Sy --noconfirm --needed git curl ca-certificates wget less nano unzip zip xz ripgrep python python-pip nodejs npm sudo shadow"
        ),
        new Distro(
            "gentoo", "Gentoo", "G",
            "Source-based • Portage • 249 MB base",
            "Highly customizable source-based distribution managed by Portage and OpenRC.",
            "~249 MB",
            0xFF54487A, 248503064L,
            "https://distfiles.gentoo.org/releases/arm64/autobuilds/20261227T234611Z/stage3-arm64-openrc-20261227T234611Z.tar.xz",
            "582996179eac622543c831dc5013098e92884391cae0ba57c144b35d83c29300",
            "set -e; emerge-webrsync; emerge --ask=n --noreplace app-admin/sudo net-misc/curl app-misc/ca-certificates dev-vcs/git net-misc/wget app-editors/nano app-arch/unzip app-arch/zip app-arch/xz-utils sys-apps/less sys-apps/ripgrep dev-lang/python dev-python/pip net-libs/nodejs"
        )
    };

    static final Object LOCK = new Object();
    static final StringBuilder LOG = new StringBuilder();
    private static volatile boolean dnsMonitorRegistered;
    private static volatile ConnectivityManager.NetworkCallback dnsNetworkCallback;

    static volatile boolean running;
    static volatile boolean succeeded;
    static volatile boolean failed;
    static volatile int progress;
    static volatile boolean indeterminate;
    static volatile String activeDistro = "";
    static volatile String phase = "";
    static volatile String error = null;
    static volatile long bytesRead = 0;
    static volatile long bytesTotal = 0;
    static volatile String lastLine = "";

    private static final int MAX_LOG_CHARS = 24000;
    /** Portage cannot use Linux namespaces or its sandbox inside proot; binpkgs avoid compiling. */
    private static final String EMERGE_PROOT_FEATURES =
        "-sandbox -usersandbox -ipc-sandbox -network-sandbox -pid-sandbox -mount-sandbox";
    private static final String READY_MARKER = ".rscode-ready";
    private static final String READY_MARKER_VERSION = "rscode-user-v2";
    private static final String SETUP_USER_SCRIPT =
        "set -e; " +
        "if ! id -u rscode >/dev/null 2>&1; then " +
          "if ! grep -q ':1000:' /etc/group 2>/dev/null; then " +
            "if command -v groupadd >/dev/null 2>&1; then groupadd -g 1000 rscode; else addgroup -g 1000 rscode; fi; " +
          "fi; " +
          "if command -v useradd >/dev/null 2>&1; then " +
            "useradd -m -u 1000 -g 1000 -s /bin/bash rscode 2>/dev/null || useradd -m -u 1000 -s /bin/bash rscode; " +
          "else " +
            "adduser -D -u 1000 -s /bin/bash rscode; " +
          "fi; " +
        "fi; " +
        "mkdir -p /home/rscode; chown -R 1000:1000 /home/rscode 2>/dev/null || true; " +
        "mkdir -p /etc/sudoers.d; " +
        "printf 'rscode ALL=(ALL:ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/rscode; " +
        "chmod 0440 /etc/sudoers.d/rscode; chown root:root /etc/sudoers.d/rscode 2>/dev/null || true; " +
        "if [ -f /etc/sudoers ]; then " +
          "grep -Eq '^[@#]includedir[[:space:]]+/etc/sudoers.d' /etc/sudoers || printf '\\n@includedir /etc/sudoers.d\\n' >> /etc/sudoers; " +
          "chmod 0440 /etc/sudoers; " +
        "fi; " +
        "SUDO_BIN=$(command -v sudo 2>/dev/null || true); " +
        "if [ -n \"$SUDO_BIN\" ]; then chown root:root \"$SUDO_BIN\" 2>/dev/null || true; chmod 4755 \"$SUDO_BIN\"; fi; " +
        "chown root:root /etc/sudo.conf 2>/dev/null || true; " +
        "passwd -d rscode >/dev/null 2>&1 || true; " +
        "id rscode";

    private RSCodeProotInstaller() {}

    static Distro distro(String id) {
        if (id == null) return null;
        for (Distro distro : DISTROS) {
            if (distro.id.equals(id)) return distro;
        }
        return null;
    }

    static File prootRoot(Context context) {
        return new File(context.getFilesDir(), "proot");
    }

    static File distroDir(Context context, String id) {
        return new File(prootRoot(context), id);
    }

    static File rootfsDir(Context context, String id) {
        return new File(distroDir(context, id), "rootfs");
    }

    static boolean isInstalled(Context context, String id) {
        if (distro(id) == null) return false;
        File dir = distroDir(context, id);
        File rootfs = rootfsDir(context, id);
        File marker = new File(dir, READY_MARKER);
        if (!marker.isFile() || !rootfs.isDirectory() || !new File(rootfs, "usr").isDirectory()
                || !new File(rootfs, "bin").isDirectory() || !new File(rootfs, "home/rscode").isDirectory()) {
            return false;
        }
        try {
            String text = new String(Files.readAllBytes(marker.toPath()), StandardCharsets.UTF_8);
            return text.startsWith(READY_MARKER_VERSION + "\n");
        } catch (IOException error) {
            return false;
        }
    }

    static void resetState(String id) {
        synchronized (LOCK) {
            LOG.setLength(0);
        }
        activeDistro = id == null ? "" : id;
        running = false;
        succeeded = false;
        failed = false;
        progress = 0;
        indeterminate = false;
        phase = "";
        error = null;
        bytesRead = 0;
        bytesTotal = 0;
        lastLine = "";
    }

    static void start(Context context, String spec) {
        final String id = parseDistroId(spec);
        final Set<String> options = parseInstallOptions(spec);
        final Distro distro = distro(id);
        if (distro == null) return;
        synchronized (LOCK) {
            if (running) return;
            resetState(id);
            running = true;
        }
        final Context app = context.getApplicationContext();
        Thread thread = new Thread(() -> install(app, distro, options), "rscode-proot-setup");
        thread.setDaemon(true);
        thread.start();
    }

    private static String parseDistroId(String spec) {
        if (spec == null) return "";
        int q = spec.indexOf('?');
        return (q >= 0 ? spec.substring(0, q) : spec).trim();
    }

    private static Set<String> parseInstallOptions(String spec) {
        Set<String> opts = new LinkedHashSet<>();
        if (spec == null) return opts;
        int q = spec.indexOf("?opt=");
        if (q < 0) {
            opts.add("git");
            return opts;
        }
        String raw = spec.substring(q + 5);
        for (String item : raw.split(",")) {
            String trimmed = item.trim().toLowerCase(Locale.US);
            if (!trimmed.isEmpty()) opts.add(trimmed);
        }
        return opts;
    }

    private static String buildInstallCommand(Distro distro, Set<String> opts) {
        List<String> pkgs = new ArrayList<>();
        if ("debian".equals(distro.id) || "ubuntu".equals(distro.id)) {
            Collections.addAll(pkgs, "curl", "ca-certificates", "sudo", "passwd");
            if (opts.contains("git")) pkgs.add("git");
            // Debian splits venv out of python3: without python3-venv `python3 -m venv .venv` fails.
            if (opts.contains("python")) Collections.addAll(pkgs, "python3", "python3-pip", "python3-venv");
            if (opts.contains("node")) Collections.addAll(pkgs, "nodejs", "npm");
            if (opts.contains("tools")) Collections.addAll(pkgs, "ripgrep", "wget", "less", "nano", "unzip", "zip", "xz-utils");
            return "set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq --no-install-recommends "
                + String.join(" ", pkgs) + "; apt-get clean; rm -rf /var/lib/apt/lists/*";
        }
        if ("fedora".equals(distro.id)) {
            Collections.addAll(pkgs, "curl", "ca-certificates", "sudo", "shadow-utils");
            if (opts.contains("git")) pkgs.add("git");
            if (opts.contains("python")) Collections.addAll(pkgs, "python3", "python3-pip");
            if (opts.contains("node")) Collections.addAll(pkgs, "nodejs", "npm");
            if (opts.contains("tools")) Collections.addAll(pkgs, "ripgrep", "wget", "less", "nano", "unzip", "zip", "xz");
            return "set -e; dnf -y --setopt=install_weak_deps=False install "
                + String.join(" ", pkgs) + "; dnf clean all";
        }
        if ("alpine".equals(distro.id)) {
            Collections.addAll(pkgs, "curl", "ca-certificates", "bash", "sudo", "shadow", "gcompat");
            if (opts.contains("git")) pkgs.add("git");
            if (opts.contains("python")) Collections.addAll(pkgs, "python3", "py3-pip");
            if (opts.contains("node")) Collections.addAll(pkgs, "nodejs", "npm");
            if (opts.contains("tools")) Collections.addAll(pkgs, "ripgrep", "wget", "less", "nano", "unzip", "zip", "xz");
            return "set -e; apk update; apk add --no-cache " + String.join(" ", pkgs);
        }
        if ("arch".equals(distro.id)) {
            Collections.addAll(pkgs, "curl", "ca-certificates", "sudo", "shadow");
            if (opts.contains("git")) pkgs.add("git");
            if (opts.contains("python")) Collections.addAll(pkgs, "python", "python-pip");
            if (opts.contains("node")) Collections.addAll(pkgs, "nodejs", "npm");
            if (opts.contains("tools")) Collections.addAll(pkgs, "ripgrep", "wget", "less", "nano", "unzip", "zip", "xz");
            return "set -e; pacman-key --init; pacman-key --populate archlinuxarm || true; pacman -Sy --noconfirm --needed "
                + String.join(" ", pkgs) + "; rm -rf /var/cache/pacman/pkg/*";
        }
        if ("manjaro".equals(distro.id)) {
            Collections.addAll(pkgs, "curl", "ca-certificates", "sudo", "shadow");
            if (opts.contains("git")) pkgs.add("git");
            if (opts.contains("python")) Collections.addAll(pkgs, "python", "python-pip");
            if (opts.contains("node")) Collections.addAll(pkgs, "nodejs", "npm");
            if (opts.contains("tools")) Collections.addAll(pkgs, "ripgrep", "wget", "less", "nano", "unzip", "zip", "xz");
            return "set -e; pacman-key --init; pacman-key --populate manjaro || true; pacman-key --populate archlinuxarm || true; pacman -Sy --noconfirm --needed "
                + String.join(" ", pkgs) + "; rm -rf /var/cache/pacman/pkg/*";
        }
        if ("gentoo".equals(distro.id)) {
            Collections.addAll(pkgs, "app-admin/sudo", "net-misc/curl", "app-misc/ca-certificates");
            if (opts.contains("git")) pkgs.add("dev-vcs/git");
            if (opts.contains("python")) Collections.addAll(pkgs, "dev-lang/python", "dev-python/pip");
            if (opts.contains("node")) pkgs.add("net-libs/nodejs");
            if (opts.contains("tools")) Collections.addAll(pkgs, "sys-apps/ripgrep", "net-misc/wget", "app-editors/nano", "app-arch/unzip", "app-arch/zip", "app-arch/xz-utils", "sys-apps/less");
            return "set -e; export FEATURES=\"" + EMERGE_PROOT_FEATURES + "\"; "
                + "emerge-webrsync --quiet; "
                + "emerge --ask=n --noreplace --getbinpkg --usepkg " + String.join(" ", pkgs);
        }
        return distro.installScript;
    }

    private static String buildVerifyCommand(Set<String> opts) {
        StringBuilder sb = new StringBuilder(
            "set -e; test \"$(id -un)\" = rscode; test \"$(sudo -n id -un)\" = root; curl --version | head -1"
        );
        if (opts.contains("git")) sb.append("; git --version");
        if (opts.contains("python")) sb.append("; python3 --version");
        if (opts.contains("node")) sb.append("; node --version");
        if (opts.contains("tools")) sb.append("; rg --version | head -1");
        return sb.toString();
    }

    private static Set<String> readInstalledOptions(File marker) {
        Set<String> existing = new LinkedHashSet<>();
        if (!marker.isFile()) return existing;
        try {
            String[] lines = new String(Files.readAllBytes(marker.toPath()), StandardCharsets.UTF_8).split("\n");
            for (String line : lines) {
                if (line.startsWith("opts=")) {
                    for (String item : line.substring(5).split(",")) {
                        String trimmed = item.trim();
                        if (!trimmed.isEmpty()) existing.add(trimmed);
                    }
                }
            }
        } catch (IOException ignored) {
        }
        return existing;
    }

    static void appendLog(String line) {
        if (line == null) return;
        synchronized (LOCK) {
            LOG.append(line).append('\n');
            if (LOG.length() > MAX_LOG_CHARS) {
                LOG.delete(0, LOG.length() - MAX_LOG_CHARS);
            }
        }
        lastLine = line;
    }

    static String logTail() {
        synchronized (LOCK) {
            return LOG.toString();
        }
    }

    static String formatBytes(long bytes) {
        if (bytes < 1024) return bytes + " B";
        if (bytes < 1024 * 1024) return String.format(Locale.US, "%.1f KB", bytes / 1024.0);
        return String.format(Locale.US, "%.1f MB", bytes / (1024.0 * 1024.0));
    }

    private static void install(Context context, Distro distro, Set<String> options) {
        try {
            File filesDir = context.getFilesDir();
            File nativeDir = new File(context.getApplicationInfo().nativeLibraryDir);
            File prootRoot = new File(filesDir, "proot");
            File libDir = new File(prootRoot, "lib");
            File tmpDir = new File(prootRoot, "tmp");
            File distroDir = new File(prootRoot, distro.id);
            File rootfs = new File(distroDir, "rootfs");
            File archive = new File(distroDir, "rootfs.tar.xz");
            File resolv = new File(prootRoot, "resolv.conf");
            File readyMarker = new File(distroDir, READY_MARKER);

            boolean baseReady = isInstalled(context, distro.id);
            Set<String> effectiveOpts = new LinkedHashSet<>(options);
            if (baseReady) {
                Set<String> prevOpts = readInstalledOptions(readyMarker);
                if (prevOpts.containsAll(options)) {
                    ensurePackageWrappers(distroDir, rootfs);
                    appendLog("Existing " + distro.name + " container found.");
                    progress = 100;
                    phase = "Ready";
                    succeeded = true;
                    running = false;
                    return;
                }
                effectiveOpts.addAll(prevOpts);
                appendLog("Updating existing " + distro.name + " container with selected runtimes…");
            }

            indeterminate = false;
            progress = 2;
            phase = "Preparing proot runtime…";
            ensureDir(libDir);
            ensureDir(tmpDir);
            ensureDir(distroDir);
            requireFile(new File(nativeDir, "libproot.so"), "proot executable");
            requireFile(new File(nativeDir, "libproot_loader.so"), "proot loader");
            requireFile(new File(nativeDir, "libxz.so"), "xz executable");
            copyExecutableLib(nativeDir, "libproot_talloc.so", new File(libDir, "libtalloc.so.2"));
            copyExecutableLib(nativeDir, "libproot_shmem.so", new File(libDir, "libandroid-shmem.so"));
            copyExecutableLib(nativeDir, "libproot_lzma.so", new File(libDir, "liblzma.so.5"));
            refreshDns(context);
            appendLog("Runtime ready (" + libDir.getAbsolutePath() + ")");

            if (!baseReady) {
                progress = 5;
                phase = "Downloading " + distro.name + " base image…";
                boolean haveArchive = archive.isFile() && archive.length() == distro.downloadSize && distro.sha256.equalsIgnoreCase(sha256File(archive));
                if (!haveArchive) {
                    deleteTree(archive);
                    download(distro, archive);
                } else {
                    appendLog("Using verified cached base image.");
                }
                bytesTotal = archive.length();
                bytesRead = bytesTotal;
                appendLog("Downloaded " + formatBytes(bytesTotal) + " (SHA-256 verified)");

                progress = 54;
                indeterminate = true;
                phase = "Extracting " + distro.name + " files…";
                appendLog("Extracting base image…");
                deleteTree(rootfs);
                ensureDir(rootfs);
                // Proot-distro images have a single top-level directory; Gentoo's stage3
                // tarball extracts its usr/, bin/, etc/ entries directly into the rootfs.
                extractXz(context, distro, archive, rootfs, libDir, nativeDir, tmpDir, !"gentoo".equals(distro.id));
                appendLog("Extracted base image (" + rootfs.getAbsolutePath() + ")");
                deleteTree(archive);
            }
            ensureDir(new File(rootfs, "proc"));
            ensureDir(new File(rootfs, "sys"));
            ensureDir(new File(rootfs, "tmp"));
            ensureDir(new File(rootfs, "root"));
            File rootResolv = new File(rootfs, "etc/resolv.conf");
            try {
                copyFile(resolv, rootResolv);
            } catch (IOException ignored) {
            }
            indeterminate = false;
            progress = 58;

            String installCommand = buildInstallCommand(distro, effectiveOpts);
            phase = effectiveOpts.isEmpty() ? "Installing minimal container base…" : "Installing selected tools (" + String.join(", ", effectiveOpts) + ")…";
            appendLog("Installing packages in " + distro.name + "…");
            final int[] lineCounter = {0};
            int rc = runProot(context, rootfs, libDir, tmpDir, nativeDir, "/bin/sh", new String[]{"-c", installCommand}, line -> {
                appendLog(line);
                int count = ++lineCounter[0];
                if (count % 4 == 0) {
                    int next = Math.min(92, progress + 1);
                    if (next > progress) progress = next;
                }
                if (!line.trim().isEmpty()) phase = "Installing packages • " + trimForPhase(line);
            });
            if (rc != 0) {
                throw new IOException("Package installation failed (exit " + rc + "). " + lastMeaningfulLog());
            }
            appendLog("Selected packages installed.");
            ensurePackageWrappers(distroDir, rootfs);

            progress = 93;
            indeterminate = true;
            phase = "Configuring rscode user…";
            appendLog("Configuring default user rscode…");
            int setupUser = runProot(context, rootfs, libDir, tmpDir, nativeDir, "/bin/sh", new String[]{"-c", SETUP_USER_SCRIPT}, RSCodeProotInstaller::appendLog);
            if (setupUser != 0) {
                throw new IOException("Could not configure rscode user (exit " + setupUser + "). " + lastMeaningfulLog());
            }
            appendLog("Default user rscode created with passwordless sudo.");

            progress = 95;
            indeterminate = true;
            phase = "Verifying the environment…";
            List<String> versions = new ArrayList<>();
            int check = runProot(context, rootfs, libDir, tmpDir, nativeDir, true, "/bin/sh", new String[]{
                "-c",
                buildVerifyCommand(effectiveOpts)
            }, line -> {
                appendLog(line);
                if (!line.trim().isEmpty()) versions.add(line.trim());
            });
            if (check != 0) {
                throw new IOException("Environment check failed (exit " + check + "). " + lastMeaningfulLog());
            }
            ensureDir(new File(rootfs, "proc"));
            ensureDir(new File(rootfs, "sys"));
            ensureDir(new File(rootfs, "root"));
            writeText(readyMarker, READY_MARKER_VERSION + "\n" + distro.id + "\n" + System.currentTimeMillis() + "\nopts=" + String.join(",", effectiveOpts) + "\n");
            appendLog("Installed: " + (versions.isEmpty() ? "curl, sudo" : String.join(" | ", versions)));
            indeterminate = false;
            progress = 100;
            phase = "Ready";
            succeeded = true;
        } catch (Throwable caught) {
            String message = caught.getMessage();
            if (message == null || message.trim().isEmpty()) message = caught.getClass().getSimpleName();
            appendLog("ERROR: " + message);
            error = message;
            failed = true;
        } finally {
            indeterminate = false;
            running = false;
        }
    }

    static void ensurePackageWrappers(Context context) {
        if (context == null) return;
        for (Distro distro : DISTROS) {
            try {
                if (!isInstalled(context, distro.id)) continue;
                ensurePackageWrappers(distroDir(context, distro.id), rootfsDir(context, distro.id));
            } catch (Throwable ignored) {
            }
        }
    }

    /**
     * Rootfs system directories are read-only for the default non-root `rscode` user
     * (as in proot-distro images), so package managers invoked directly from the
     * integrated terminal fail with permission/unpack errors even though passwordless
     * sudo is configured. Install small PATH wrappers in /usr/local/bin that re-exec the
     * real package manager through `sudo -n` when not already root.
     */
    private static void ensurePackageWrappers(File distroDir, File rootfs) {
        if (distroDir == null || rootfs == null || !rootfs.isDirectory()) return;
        File localBin = new File(rootfs, "usr/local/bin");
        try {
            ensureDir(localBin);
        } catch (IOException ignored) {
            return;
        }
        ensurePackageWrapper(localBin, rootfs, "apt", "/usr/bin/apt");
        ensurePackageWrapper(localBin, rootfs, "apt-get", "/usr/bin/apt-get");
        ensurePackageWrapper(localBin, rootfs, "aptitude", "/usr/bin/aptitude");
        ensurePackageWrapper(localBin, rootfs, "dpkg", "/usr/bin/dpkg");
        ensurePackageWrapper(localBin, rootfs, "dnf", "/usr/bin/dnf");
        ensurePackageWrapper(localBin, rootfs, "dnf5", "/usr/bin/dnf5");
        ensurePackageWrapper(localBin, rootfs, "yum", "/usr/bin/yum");
        ensurePackageWrapper(localBin, rootfs, "rpm", "/usr/bin/rpm");
        ensurePackageWrapper(localBin, rootfs, "pacman", "/usr/bin/pacman");
        ensurePackageWrapper(localBin, rootfs, "emerge", "/usr/bin/emerge");
        ensurePackageWrapper(localBin, rootfs, "apk", "/sbin/apk");
        ensurePackageWrapper(localBin, rootfs, "apk", "/usr/bin/apk");
    }

    private static void ensurePackageWrapper(File localBin, File rootfs, String name, String guestBinary) {
        File real = new File(rootfs, guestBinary.replaceFirst("^/+", ""));
        if (!real.exists()) return;
        String execPrefix = name.equals("emerge")
                ? "/usr/bin/env FEATURES=\"" + EMERGE_PROOT_FEATURES + "\" "
                : "";
        String script = "#!/bin/sh\n"
                + "# RSCode package manager wrapper: use passwordless sudo when not root.\n"
                + "if [ \"$(id -u)\" -eq 0 ]; then\n"
                + "  exec " + execPrefix + guestBinary + " \"$@\"\n"
                + "fi\n"
                + "exec /usr/bin/sudo -n " + execPrefix + guestBinary + " \"$@\"\n";
        File wrapper = new File(localBin, name);
        try {
            writeText(wrapper, script);
            wrapper.setReadable(true, false);
            wrapper.setWritable(true, true);
            wrapper.setExecutable(true, false);
        } catch (Throwable ignored) {
        }
    }

    private static String trimForPhase(String line) {
        String clean = line.replace('\r', ' ').trim();
        if (clean.length() > 72) clean = clean.substring(0, 71) + "…";
        return clean;
    }

    private static String lastMeaningfulLog() {
        String[] lines = logTail().split("\\r?\\n");
        for (int i = lines.length - 1; i >= 0; i--) {
            String line = lines[i].trim();
            if (!line.isEmpty() && !line.startsWith("ERROR:")) {
                if (line.length() > 180) line = line.substring(line.length() - 180);
                return line;
            }
        }
        return "";
    }

    private static void download(Distro distro, File destination) throws Exception {
        bytesRead = 0;
        bytesTotal = distro.downloadSize;
        appendLog("GET " + distro.url);
        URL current = new URL(distro.url);
        HttpURLConnection connection = null;
        for (int redirect = 0; redirect <= 8; redirect++) {
            connection = (HttpURLConnection) current.openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(30_000);
            connection.setReadTimeout(90_000);
            connection.setUseCaches(false);
            connection.setRequestProperty("User-Agent", "RSCode-Android/1.0");
            connection.setRequestProperty("Accept", "*/*");
            int status = connection.getResponseCode();
            if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308) {
                String location = connection.getHeaderField("Location");
                connection.disconnect();
                if (location == null || location.isEmpty()) throw new IOException("Download redirect without a location");
                URL next = new URL(current, location);
                if (!"https".equalsIgnoreCase(next.getProtocol())) {
                    throw new IOException("Refusing insecure redirect to " + next);
                }
                if (redirect == 8) throw new IOException("Too many download redirects");
                current = next;
                continue;
            }
            if (status != 200) {
                connection.disconnect();
                throw new IOException("Download failed: HTTP " + status);
            }
            long length = connection.getContentLengthLong();
            if (length > 0) bytesTotal = length;
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            long total = 0;
            byte[] buffer = new byte[128 * 1024];
            long lastUi = 0;
            try (InputStream input = new BufferedInputStream(connection.getInputStream(), 256 * 1024);
                 OutputStream output = new FileOutputStream(destination)) {
                int read;
                while ((read = input.read(buffer)) > 0) {
                    output.write(buffer, 0, read);
                    digest.update(buffer, 0, read);
                    total += read;
                    bytesRead = total;
                    long now = System.currentTimeMillis();
                    if (now - lastUi > 120) {
                        lastUi = now;
                        long denominator = bytesTotal > 0 ? bytesTotal : distro.downloadSize;
                        int next = denominator > 0 ? 5 + (int) Math.min(28, (27.0 * total) / denominator) : 20;
                        if (next > progress) progress = next;
                        phase = "Downloading " + distro.name + " base image… " + formatBytes(total) + " / " + formatBytes(denominator);
                    }
                }
            } finally {
                connection.disconnect();
            }
            String actual = hex(digest.digest());
            if (!actual.equalsIgnoreCase(distro.sha256)) {
                deleteTree(destination);
                throw new IOException("Downloaded image checksum did not match");
            }
            bytesRead = total;
            bytesTotal = total;
            progress = 35;
            return;
        }
        throw new IOException("Download failed");
    }

    private static void extractXz(Context context, Distro distro, File archive, File rootfs, File libDir, File nativeDir, File tmpDir, boolean stripTopLevel) throws Exception {
        File xz = new File(nativeDir, "libxz.so");
        ProcessBuilder builder = new ProcessBuilder(xz.getAbsolutePath(), "-dc", archive.getAbsolutePath());
        Map<String, String> env = builder.environment();
        env.put("LD_LIBRARY_PATH", libDir.getAbsolutePath() + pathSuffix(env.get("LD_LIBRARY_PATH")));
        builder.redirectErrorStream(false);
        Process process = builder.start();
        StringBuilder errors = new StringBuilder();
        Thread errorThread = new Thread(() -> {
            try (BufferedReader reader = new BufferedReader(new InputStreamReader(process.getErrorStream(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    if (errors.length() < 4000) errors.append(line).append('\n');
                }
            } catch (IOException ignored) {
            }
        }, "rscode-xz-stderr");
        errorThread.setDaemon(true);
        errorThread.start();
        try {
            RSCodeTarExtractor.extract(process.getInputStream(), rootfs, bytes -> {
                // Extraction progress is intentionally indeterminate in the UI; keep bytesRead for detail/log.
                bytesRead = bytes;
            }, stripTopLevel);
            int rc = process.waitFor();
            errorThread.join(1000);
            if (rc != 0) {
                String detail = errors.toString().trim();
                throw new IOException("Could not extract " + distro.name + " image (xz exit " + rc + ")" + (detail.isEmpty() ? "" : ": " + detail));
            }
        } catch (IOException | RuntimeException error) {
            process.destroyForcibly();
            throw error;
        }
    }

    private static int runProot(Context context, File rootfs, File libDir, File tmpDir, File nativeDir,
                                String command, String[] args, LineSink sink) throws Exception {
        return runProot(context, rootfs, libDir, tmpDir, nativeDir, false, command, args, sink);
    }

    private static int runProot(Context context, File rootfs, File libDir, File tmpDir, File nativeDir,
                                boolean asRscode, String command, String[] args, LineSink sink) throws Exception {
        File filesDir = context.getFilesDir();
        File resolv = new File(filesDir, "proot/resolv.conf");
        List<String> cmd = new ArrayList<>();
        File proot = new File(nativeDir, "libproot.so");
        cmd.add(proot.getAbsolutePath());
        cmd.add("-L");
        cmd.add("--kernel-release=6.2.1-PRoot-Distro");
        cmd.add("--link2symlink");
        cmd.add("--kill-on-exit");
        cmd.add("--sysvipc");
        cmd.add("--rootfs=" + rootfs.getAbsolutePath());
        cmd.add(asRscode ? "--change-id=1000:1000" : "--root-id");
        cmd.add("--cwd=" + (asRscode ? "/home/rscode" : "/root"));
        cmd.add("--bind=/dev");
        cmd.add("--bind=/dev/urandom:/dev/random");
        cmd.add("--bind=/proc");
        cmd.add("--bind=/proc/self/fd:/dev/fd");
        cmd.add("--bind=/proc/self/fd/0:/dev/stdin");
        cmd.add("--bind=/proc/self/fd/1:/dev/stdout");
        cmd.add("--bind=/proc/self/fd/2:/dev/stderr");
        cmd.add("--bind=/sys");
        if (resolv.isFile()) cmd.add("--bind=" + resolv.getAbsolutePath() + ":/etc/resolv.conf");
        File storage = new File("/storage/emulated/0");
        if (storage.isDirectory()) {
            cmd.add("--bind=/storage/emulated/0:/storage/emulated/0");
            cmd.add("--bind=/storage/emulated/0:/sdcard");
        }
        cmd.add("--bind=" + filesDir.getAbsolutePath() + ":" + filesDir.getAbsolutePath());
        cmd.add("/usr/bin/env");
        cmd.add("-i");
        cmd.add("HOME=" + (asRscode ? "/home/rscode" : "/root"));
        cmd.add("USER=" + (asRscode ? "rscode" : "root"));
        cmd.add("LOGNAME=" + (asRscode ? "rscode" : "root"));
        cmd.add("SHELL=/bin/bash");
        cmd.add("LANG=C.UTF-8");
        cmd.add("TERM=xterm-256color");
        cmd.add("TMPDIR=/tmp");
        cmd.add("PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin");
        cmd.add("GIT_CONFIG_COUNT=2");
        cmd.add("GIT_CONFIG_KEY_0=safe.directory");
        cmd.add("GIT_CONFIG_VALUE_0=*");
        cmd.add("GIT_CONFIG_KEY_1=core.filemode");
        cmd.add("GIT_CONFIG_VALUE_1=false");
        cmd.add(command);
        for (String arg : args) cmd.add(arg);

        ProcessBuilder builder = new ProcessBuilder(cmd);
        Map<String, String> env = builder.environment();
        env.put("LD_LIBRARY_PATH", libDir.getAbsolutePath() + pathSuffix(env.get("LD_LIBRARY_PATH")));
        env.put("PROOT_LOADER", new File(nativeDir, "libproot_loader.so").getAbsolutePath());
        env.put("PROOT_TMP_DIR", tmpDir.getAbsolutePath());
        env.put("PROOT_NO_SECCOMP", "1");
        builder.redirectErrorStream(true);
        Process process = builder.start();
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(process.getInputStream(), StandardCharsets.UTF_8), 64 * 1024)) {
            String line;
            while ((line = reader.readLine()) != null) {
                sink.onLine(line);
            }
        }
        return process.waitFor();
    }

    /**
     * Rewrites every proot resolver file from the current Android network. Called on launch,
     * on resume and whenever the default network changes; the bind-mounted proot/resolv.conf
     * is what glibc programs in a container read. Without ACCESS_NETWORK_STATE,
     * getLinkProperties() failed and containers were stuck with the 1.1.1.1/8.8.8.8 fallback.
     */
    static synchronized void refreshDns(Context context) {
        if (context == null) return;
        Context app = context.getApplicationContext();
        if (app == null) app = context;
        File filesDir = app.getFilesDir();
        if (filesDir == null) return;
        String text = resolvConfText(app);
        File prootRoot = new File(filesDir, "proot");
        if (!prootRoot.isDirectory() && !prootRoot.mkdirs()) return;
        try {
            writeTextAtomically(new File(prootRoot, "resolv.conf"), text);
        } catch (IOException ignored) {
        }
        for (Distro distro : DISTROS) {
            try {
                if (!isInstalled(app, distro.id)) continue;
                File etc = new File(rootfsDir(app, distro.id), "etc");
                if (!etc.isDirectory()) etc.mkdirs();
                writeTextAtomically(new File(etc, "resolv.conf"), text);
            } catch (Throwable ignored) {
            }
        }
    }

    /** Keeps proot/resolv.conf in step with Wi-Fi/mobile network switches while RSCode runs. */
    static void startNetworkMonitor(Context context) {
        if (context == null || dnsMonitorRegistered) return;
        // Final: the network callback below captures it.
        Context application = context.getApplicationContext();
        final Context app = application != null ? application : context;
        try {
            ConnectivityManager manager = (ConnectivityManager) app.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (manager == null) return;
            ConnectivityManager.NetworkCallback callback = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(Network network) {
                    refreshDns(app);
                }

                @Override
                public void onLinkPropertiesChanged(Network network, LinkProperties properties) {
                    refreshDns(app);
                }

                @Override
                public void onLost(Network network) {
                    refreshDns(app);
                }
            };
            manager.registerDefaultNetworkCallback(callback);
            dnsNetworkCallback = callback;
            dnsMonitorRegistered = true;
        } catch (Throwable ignored) {
        }
    }

    private static String resolvConfText(Context context) {
        List<String> ipv4 = new ArrayList<>();
        List<String> ipv6 = new ArrayList<>();
        try {
            ConnectivityManager manager = (ConnectivityManager) context.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (manager != null) {
                Network active = manager.getActiveNetwork();
                if (active != null) {
                    collectDnsServers(manager.getLinkProperties(active), ipv4, ipv6);
                }
                if (ipv4.isEmpty() && ipv6.isEmpty()) {
                    for (Network network : manager.getAllNetworks()) {
                        collectDnsServers(manager.getLinkProperties(network), ipv4, ipv6);
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        if (ipv4.isEmpty() && ipv6.isEmpty()) {
            ipv4.add("1.1.1.1");
            ipv4.add("8.8.8.8");
        }
        StringBuilder text = new StringBuilder();
        for (String server : ipv4) text.append("nameserver ").append(server).append('\n');
        for (String server : ipv6) text.append("nameserver ").append(server).append('\n');
        return text.toString();
    }

    private static void collectDnsServers(LinkProperties properties, List<String> ipv4, List<String> ipv6) {
        if (properties == null) return;
        for (InetAddress address : properties.getDnsServers()) {
            if (address == null) continue;
            String host = address.getHostAddress();
            if (host == null) continue;
            int zone = host.indexOf('%');
            if (zone >= 0) host = host.substring(0, zone);
            if (host.isEmpty()) continue;
            String lower = host.toLowerCase(Locale.US);
            // Link-local IPv6 DNS entries include a scope that Android's LinkProperties may
            // already strip; they are unreachable from a container without the interface scope.
            if (lower.startsWith("fe80:")) continue;
            if (ipv4.contains(host) || ipv6.contains(host)) continue;
            (host.indexOf(':') >= 0 ? ipv6 : ipv4).add(host);
        }
    }

    private static void writeTextAtomically(File file, String text) throws IOException {
        File parent = file.getParentFile();
        if (parent != null && !parent.isDirectory()) parent.mkdirs();
        File temporary = new File(parent, file.getName() + ".tmp");
        writeText(temporary, text);
        if (!temporary.renameTo(file)) {
            if (file.exists()) file.delete();
            if (!temporary.renameTo(file)) {
                writeText(file, text);
                temporary.delete();
            }
        }
    }

    private static String pathSuffix(String existing) {
        return existing == null || existing.isEmpty() ? "" : ":" + existing;
    }

    private static void copyExecutableLib(File nativeDir, String name, File destination) throws IOException {
        File source = new File(nativeDir, name);
        requireFile(source, name);
        copyFile(source, destination);
    }

    private static void requireFile(File file, String what) throws IOException {
        if (!file.isFile()) throw new IOException("Packaged " + what + " is missing: " + file.getAbsolutePath());
    }

    private static void copyFile(File source, File destination) throws IOException {
        File parent = destination.getParentFile();
        if (parent != null) ensureDir(parent);
        try (InputStream in = new FileInputStream(source); OutputStream out = new FileOutputStream(destination)) {
            byte[] buffer = new byte[64 * 1024];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
            }
        }
    }

    private static void writeText(File file, String text) throws IOException {
        File parent = file.getParentFile();
        if (parent != null) ensureDir(parent);
        try (FileOutputStream out = new FileOutputStream(file)) {
            out.write(text.getBytes(StandardCharsets.UTF_8));
        }
    }

    private static void ensureDir(File dir) throws IOException {
        if (!dir.mkdirs() && !dir.isDirectory()) throw new IOException("Cannot create directory " + dir);
    }

    private static String sha256File(File file) {
        try (InputStream in = new FileInputStream(file)) {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] buffer = new byte[128 * 1024];
            int read;
            while ((read = in.read(buffer)) > 0) digest.update(buffer, 0, read);
            return hex(digest.digest());
        } catch (Exception error) {
            return "";
        }
    }

    private static String hex(byte[] bytes) {
        StringBuilder out = new StringBuilder(bytes.length * 2);
        for (byte value : bytes) {
            out.append(String.format(Locale.US, "%02x", value & 0xff));
        }
        return out.toString();
    }

    /** Deletes a file tree without ever following symlinks out of it. */
    static void deleteTree(File target) {
        if (target == null) return;
        Path path = target.toPath();
        if (Files.isSymbolicLink(path)) {
            try { Files.deleteIfExists(path); } catch (IOException ignored) {}
            return;
        }
        if (target.isDirectory()) {
            File[] children = target.listFiles();
            if (children != null) {
                for (File child : children) deleteTree(child);
            }
        }
        try { Files.deleteIfExists(path); } catch (IOException ignored) {}
    }
}
