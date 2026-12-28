package com.anything.rscode;

import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.attribute.PosixFilePermission;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.EnumSet;
import java.util.List;
import java.util.Set;

/**
 * Minimal streaming tar extractor for RSCode's proot rootfs archives. Handles ustar, pax
 * extended headers and GNU long names, regular files, directories, symlinks and hardlinks;
 * device/fifo nodes are skipped because proot binds the host /dev. Paths are confined to the
 * destination. Proot-distro archives wrap everything in one top-level directory, stripped by
 * default; distro stage3 archives (Gentoo) extract directly at the rootfs.
 */
final class RSCodeTarExtractor {
    interface Progress {
        void onBytesRead(long bytes);
    }

    private static final int BLOCK = 512;

    private RSCodeTarExtractor() {}

    static void extract(InputStream raw, File destination, Progress progress) throws IOException {
        extract(raw, destination, progress, true);
    }

    static void extract(InputStream raw, File destination, Progress progress, boolean stripTopLevel) throws IOException {
        if (!destination.mkdirs() && !destination.isDirectory()) {
            throw new IOException("Cannot create " + destination);
        }
        final Path root = destination.toPath().toAbsolutePath().normalize();
        final String rootCanonical = root.toFile().getCanonicalPath();
        CountingInputStream in = new CountingInputStream(new BufferedInputStream(raw, 128 * 1024), progress);
        byte[] header = new byte[BLOCK];
        byte[] buffer = new byte[128 * 1024];
        String stripTop = null;
        boolean sawFirst = false;
        String paxPath = null;
        String paxLink = null;
        long paxSize = -1;
        String gnuPath = null;
        String gnuLink = null;
        final List<Object[]> directoryModes = new ArrayList<>();
        final List<Object[]> pendingHardlinks = new ArrayList<>();

        while (true) {
            if (!readHeader(in, header)) {
                break;
            }
            if (isZeroBlock(header)) {
                break;
            }
            long headerSize = parseNumber(header, 124, 12);
            long size = headerSize;
            int mode = (int) parseNumber(header, 100, 8);
            char type = (char) (header[156] & 0xff);
            if (type == 0) {
                type = '0';
            }
            String name = fieldString(header, 0, 100);
            String prefix = fieldString(header, 345, 155);
            if (!prefix.isEmpty()) {
                name = prefix + "/" + name;
            }
            String linkName = fieldString(header, 157, 100);

            if (type == 'x') {
                byte[] data = readMetadata(in, headerSize);
                skipPadding(in, headerSize);
                Pax pax = parsePax(data);
                if (pax.path != null) paxPath = pax.path;
                if (pax.link != null) paxLink = pax.link;
                if (pax.size >= 0) paxSize = pax.size;
                continue;
            }
            if (type == 'g') {
                skipData(in, headerSize);
                continue;
            }
            if (type == 'L') {
                gnuPath = cString(readMetadata(in, headerSize));
                skipPadding(in, headerSize);
                continue;
            }
            if (type == 'K') {
                gnuLink = cString(readMetadata(in, headerSize));
                skipPadding(in, headerSize);
                continue;
            }

            if (paxPath != null) {
                name = paxPath;
                paxPath = null;
            }
            if (gnuPath != null) {
                name = gnuPath;
                gnuPath = null;
            }
            if (paxLink != null) {
                linkName = paxLink;
                paxLink = null;
            }
            if (gnuLink != null) {
                linkName = gnuLink;
                gnuLink = null;
            }
            if (paxSize >= 0) {
                size = paxSize;
                paxSize = -1;
            }

            List<String> parts = pathComponents(name);
            if (parts.isEmpty()) {
                skipData(in, size);
                continue;
            }
            if (!sawFirst) {
                sawFirst = true;
                if (stripTopLevel && type == '5' && parts.size() == 1) {
                    stripTop = parts.get(0);
                } else {
                    stripTop = "";
                }
            }
            if (!stripTop.isEmpty() && !parts.isEmpty() && parts.get(0).equals(stripTop)) {
                parts.remove(0);
            }
            if (parts.isEmpty()) {
                skipData(in, size);
                continue;
            }
            File target = resolve(root, rootCanonical, parts);
            if (type == '5') {
                if (!target.exists() && !target.mkdirs() && !target.isDirectory()) {
                    throw new IOException("Cannot create directory " + target);
                }
                directoryModes.add(new Object[]{target, mode});
                skipData(in, size);
            } else if (type == '0' || type == '7') {
                File parent = target.getParentFile();
                if (parent != null && !parent.exists() && !parent.mkdirs() && !parent.isDirectory()) {
                    throw new IOException("Cannot create directory " + parent);
                }
                long remaining = size;
                try (OutputStream out = new FileOutputStream(target)) {
                    while (remaining > 0) {
                        int want = (int) Math.min(buffer.length, remaining);
                        int read = in.read(buffer, 0, want);
                        if (read < 0) {
                            throw new IOException("Truncated archive entry " + name);
                        }
                        out.write(buffer, 0, read);
                        remaining -= read;
                    }
                }
                applyMode(target, mode, false);
                skipPadding(in, size);
            } else if (type == '2') {
                File parent = target.getParentFile();
                if (parent != null && !parent.exists()) {
                    parent.mkdirs();
                }
                deleteTarget(target);
                try {
                    Files.createSymbolicLink(target.toPath(), Paths.get(linkName));
                } catch (IOException error) {
                    throw new IOException("Cannot create symlink " + target + " -> " + linkName + ": " + error.getMessage());
                }
                skipData(in, size);
            } else if (type == '1') {
                pendingHardlinks.add(new Object[]{target, linkName, name});
                skipData(in, size);
            } else {
                skipData(in, size);
            }
        }

        for (Object[] pending : pendingHardlinks) {
            File target = (File) pending[0];
            String linkName = (String) pending[1];
            String sourceName = (String) pending[2];
            List<String> linkParts = pathComponents(linkName);
            if (!stripTop.isEmpty() && !linkParts.isEmpty() && linkParts.get(0).equals(stripTop)) {
                linkParts.remove(0);
            }
            if (linkParts.isEmpty()) {
                continue;
            }
            File source = resolve(root, rootCanonical, linkParts);
            File parent = target.getParentFile();
            if (parent != null && !parent.exists()) {
                parent.mkdirs();
            }
            deleteTarget(target);
            try {
                Files.createLink(target.toPath(), source.toPath());
            } catch (IOException hardlinkError) {
                if (source.isFile()) {
                    Files.copy(source.toPath(), target.toPath());
                } else {
                    try {
                        Files.createSymbolicLink(target.toPath(), Paths.get("/" + String.join("/", linkParts)));
                    } catch (IOException symlinkError) {
                        throw new IOException("Cannot create hardlink " + target + " from " + sourceName + ": " + hardlinkError.getMessage());
                    }
                }
            }
        }

        directoryModes.sort(Comparator.comparingInt((Object[] entry) -> ((File) entry[0]).getAbsolutePath().length()).reversed());
        for (Object[] entry : directoryModes) {
            applyMode((File) entry[0], (Integer) entry[1], true);
        }
    }

    private static final class Pax {
        String path;
        String link;
        long size = -1;
    }

    private static Pax parsePax(byte[] data) {
        Pax pax = new Pax();
        int at = 0;
        while (at < data.length) {
            int space = at;
            while (space < data.length && data[space] != ' ') {
                space++;
            }
            if (space >= data.length) {
                break;
            }
            int length;
            try {
                length = Integer.parseInt(new String(data, at, space - at, StandardCharsets.US_ASCII));
            } catch (NumberFormatException error) {
                break;
            }
            if (length <= 0 || at + length > data.length) {
                break;
            }
            int recordEnd = at + length;
            int bodyStart = space + 1;
            int bodyEnd = recordEnd;
            if (bodyEnd > bodyStart && data[bodyEnd - 1] == '\n') {
                bodyEnd--;
            }
            String record = new String(data, bodyStart, Math.max(0, bodyEnd - bodyStart), StandardCharsets.UTF_8);
            int equals = record.indexOf('=');
            if (equals > 0) {
                String key = record.substring(0, equals);
                String value = record.substring(equals + 1);
                if ("path".equals(key)) {
                    pax.path = value;
                } else if ("linkpath".equals(key)) {
                    pax.link = value;
                } else if ("size".equals(key)) {
                    try {
                        pax.size = Long.parseLong(value);
                    } catch (NumberFormatException ignored) {
                    }
                }
            }
            at = recordEnd;
        }
        return pax;
    }

    private static List<String> pathComponents(String raw) {
        String name = raw == null ? "" : raw;
        while (name.startsWith("./")) {
            name = name.substring(2);
        }
        if (name.startsWith("/")) {
            name = name.substring(1);
        }
        List<String> parts = new ArrayList<>();
        for (String component : name.split("/")) {
            if (component.isEmpty() || ".".equals(component)) {
                continue;
            }
            if ("..".equals(component)) {
                throw new IllegalArgumentException("Unsafe path in archive: " + raw);
            }
            parts.add(component);
        }
        return parts;
    }

    private static File resolve(Path root, String rootCanonical, List<String> parts) throws IOException {
        File target = root.toFile();
        for (String part : parts) {
            target = new File(target, part);
        }
        String path = target.getCanonicalPath();
        if (!path.equals(rootCanonical) && !path.startsWith(rootCanonical + File.separator)) {
            throw new IOException("Unsafe path outside destination: " + path);
        }
        return target;
    }

    private static void deleteTarget(File target) throws IOException {
        Path path = target.toPath();
        if (Files.isSymbolicLink(path)) {
            Files.deleteIfExists(path);
        } else if (target.isDirectory()) {
            throw new IOException("Refusing to replace directory " + target);
        } else if (target.exists()) {
            Files.deleteIfExists(path);
        }
    }

    private static void applyMode(File target, int mode, boolean directory) {
        if (mode <= 0) {
            mode = directory ? 0755 : 0644;
        }
        int bits = mode & 0777;
        Set<PosixFilePermission> permissions = EnumSet.noneOf(PosixFilePermission.class);
        if ((bits & 0400) != 0) permissions.add(PosixFilePermission.OWNER_READ);
        if ((bits & 0200) != 0) permissions.add(PosixFilePermission.OWNER_WRITE);
        if ((bits & 0100) != 0) permissions.add(PosixFilePermission.OWNER_EXECUTE);
        if ((bits & 0040) != 0) permissions.add(PosixFilePermission.GROUP_READ);
        if ((bits & 0020) != 0) permissions.add(PosixFilePermission.GROUP_WRITE);
        if ((bits & 0010) != 0) permissions.add(PosixFilePermission.GROUP_EXECUTE);
        if ((bits & 0004) != 0) permissions.add(PosixFilePermission.OTHERS_READ);
        if ((bits & 0002) != 0) permissions.add(PosixFilePermission.OTHERS_WRITE);
        if ((bits & 0001) != 0) permissions.add(PosixFilePermission.OTHERS_EXECUTE);
        try {
            Files.setPosixFilePermissions(target.toPath(), permissions);
        } catch (Throwable ignored) {
        }
    }

    private static byte[] readMetadata(InputStream in, long size) throws IOException {
        if (size < 0 || size > 16L * 1024 * 1024) {
            throw new IOException("Tar metadata entry too large: " + size);
        }
        byte[] data = new byte[(int) size];
        int offset = 0;
        while (offset < data.length) {
            int read = in.read(data, offset, data.length - offset);
            if (read < 0) {
                throw new IOException("Truncated tar archive");
            }
            offset += read;
        }
        return data;
    }

    private static void skipData(InputStream in, long size) throws IOException {
        skipFully(in, size);
        skipPadding(in, size);
    }

    private static void skipPadding(InputStream in, long size) throws IOException {
        skipFully(in, (BLOCK - (size % BLOCK)) % BLOCK);
    }

    private static void skipFully(InputStream in, long count) throws IOException {
        byte[] sink = new byte[(int) Math.min(64 * 1024, Math.max(1, count))];
        long remaining = count;
        while (remaining > 0) {
            int want = (int) Math.min(sink.length, remaining);
            int read = in.read(sink, 0, want);
            if (read < 0) {
                throw new IOException("Truncated tar archive");
            }
            remaining -= read;
        }
    }

    private static boolean readHeader(InputStream in, byte[] block) throws IOException {
        int offset = 0;
        while (offset < block.length) {
            int read = in.read(block, offset, block.length - offset);
            if (read < 0) {
                if (offset == 0) {
                    return false;
                }
                throw new IOException("Truncated tar header");
            }
            offset += read;
        }
        return true;
    }

    private static boolean isZeroBlock(byte[] block) {
        for (byte value : block) {
            if (value != 0) {
                return false;
            }
        }
        return true;
    }

    private static String fieldString(byte[] header, int offset, int length) {
        int end = offset;
        int limit = Math.min(header.length, offset + length);
        while (end < limit && header[end] != 0) {
            end++;
        }
        return new String(header, offset, end - offset, StandardCharsets.UTF_8).trim();
    }

    private static String cString(byte[] data) {
        int end = data.length;
        for (int i = 0; i < data.length; i++) {
            if (data[i] == 0) {
                end = i;
                break;
            }
        }
        String value = new String(data, 0, end, StandardCharsets.UTF_8);
        while (value.endsWith("\n") || value.endsWith("\r")) {
            value = value.substring(0, value.length() - 1);
        }
        return value;
    }

    private static long parseNumber(byte[] header, int offset, int length) {
        if ((header[offset] & 0x80) != 0) {
            long value = 0;
            for (int i = offset + 1; i < offset + length; i++) {
                value = (value << 8) | (header[i] & 0xff);
            }
            return value;
        }
        long value = 0;
        for (int i = offset; i < offset + length; i++) {
            int c = header[i] & 0xff;
            if (c == 0 || c == ' ') {
                continue;
            }
            if (c < '0' || c > '7') {
                break;
            }
            value = (value << 3) + (c - '0');
        }
        return value;
    }

    private static final class CountingInputStream extends InputStream {
        private final InputStream in;
        private final Progress progress;

        CountingInputStream(InputStream in, Progress progress) {
            this.in = in;
            this.progress = progress;
        }

        @Override
        public int read() throws IOException {
            int value = in.read();
            if (value >= 0 && progress != null) {
                progress.onBytesRead(1);
            }
            return value;
        }

        @Override
        public int read(byte[] buffer, int offset, int length) throws IOException {
            int read = in.read(buffer, offset, length);
            if (read > 0 && progress != null) {
                progress.onBytesRead(read);
            }
            return read;
        }
    }
}
