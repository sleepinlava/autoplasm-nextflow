import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.FileVisitOption
import java.nio.file.FileVisitResult
import java.nio.file.SimpleFileVisitor
import java.nio.file.attribute.BasicFileAttributes
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import groovy.json.JsonOutput
import groovy.json.JsonSlurper

/** Content identity for declared resources, computed before task-cache lookup.
 * Only a small serializable value is passed into the process. Resource bytes
 * remain in their original directory input; no per-file staging is required.
 */
class ResourceIdentity {
    /** In-JVM memo for repeated captures within one launch, keyed by real path. */
    private static final ConcurrentHashMap<String, Map> MEMO = new ConcurrentHashMap<>()
    /** Enumerate through NIO, never glob/line parsing. Follow linked resources
     * (including external targets), but fail closed on cycles, dangling links,
     * unreadable entries and special files. Root aliases have the same identity.
     * Resources must remain immutable from capture through task completion.
     */
    static List<Path> entries(Path root) {
        def base = root.toAbsolutePath().normalize()
        List<Path> result = []
        Files.walkFileTree(base, EnumSet.of(FileVisitOption.FOLLOW_LINKS), Integer.MAX_VALUE,
            new SimpleFileVisitor<Path>() {
                @Override
                FileVisitResult preVisitDirectory(Path path, BasicFileAttributes attrs) {
                    result.add(path)
                    return FileVisitResult.CONTINUE
                }
                @Override
                FileVisitResult visitFile(Path path, BasicFileAttributes attrs) {
                    if (!attrs.isRegularFile())
                        throw new IllegalArgumentException('Resource member is not a regular file: ' + path)
                    result.add(path)
                    return FileVisitResult.CONTINUE
                }
            })
        return result
    }

    static List<Path> members(Path root) {
        return entries(root).findAll { Files.isRegularFile(it) }
    }

    static Map capture(Path root) {
        def paths = entries(root)
        def result = capture(root, paths.findAll { Files.isRegularFile(it) })
        def base = root.toAbsolutePath().normalize()
        def layout = MessageDigest.getInstance('SHA-256')
        for (Path entry : paths.sort { a, b -> base.relativize(a).toString() <=> base.relativize(b).toString() }) {
            // Ignore the spelling of a root alias; retain member link topology.
            String link = entry != base && Files.isSymbolicLink(entry) ? Files.readSymbolicLink(entry).toString() : ''
            String kind = Files.isDirectory(entry) ? 'directory' : 'file'
            String permissions = Files.getPosixFilePermissions(entry).collect { it.name() }.sort().join(',')
            for (String field : [base.relativize(entry).toString(), kind, link, permissions]) {
                layout.update(field.getBytes(StandardCharsets.UTF_8))
                layout.update((byte) 0)
            }
        }
        layout.update(result.sha256.getBytes(StandardCharsets.UTF_8))
        result.schema_version = 2
        result.algorithm = 'sha256-files-v1-layout-posix-v2'
        result.entry_count = paths.size()
        result.sha256 = layout.digest().encodeHex().toString()
        return result
    }

    static Map capture(Path root, Collection<Path> members) {
        def base = root.toAbsolutePath().normalize()
        def paths = members.collect { it.toAbsolutePath().normalize() }
        if (paths.toSet().size() != paths.size())
            throw new IllegalArgumentException('Duplicate resource member path')
        paths = paths.sort { a, b -> base.relativize(a).toString() <=> base.relativize(b).toString() }
        def tree = MessageDigest.getInstance('SHA-256')
        byte[] buffer = new byte[1024 * 1024]
        long total = 0
        for (Path member : paths) {
            def relative = base.relativize(member).toString().replace(File.separatorChar, '/' as char)
            if (relative == '..' || relative.startsWith('../'))
                throw new IllegalArgumentException('Resource member outside declared root')
            if (!Files.isRegularFile(member))
                throw new IllegalArgumentException('Resource member is not a regular file: ' + member)
            def before = Files.readAttributes(member, BasicFileAttributes)
            def content = MessageDigest.getInstance('SHA-256')
            long length = 0
            Files.newInputStream(member).withCloseable { stream ->
                int count
                while ((count = stream.read(buffer)) != -1) {
                    content.update(buffer, 0, count)
                    length += count
                }
            }
            def after = Files.readAttributes(member, BasicFileAttributes)
            if (before.size() != length || before.size() != after.size() ||
                before.lastModifiedTime() != after.lastModifiedTime() || before.fileKey() != after.fileKey())
                throw new IllegalStateException('Resource changed while fingerprinting: ' + member)
            for (String field : [relative, Long.toString(length), content.digest().encodeHex().toString()]) {
                tree.update(field.getBytes(StandardCharsets.UTF_8))
                tree.update((byte) 0)
            }
            total += length
        }
        return [schema_version: 1, algorithm: 'sha256-relative-path-size-file-sha256-v1',
                file_count: paths.size(), bytes: total, sha256: tree.digest().encodeHex().toString()]
    }

    /** Stat-only fingerprint: relative path, kind, link target, permissions,
     * size and mtime of every member. No content bytes are read, so this is
     * cheap on multi-100GB database trees where a full content hash takes
     * minutes. Used to validate a cached content identity; a content change
     * that preserves path, size and mtime is not detected, which the
     * immutability requirement already forbids.
     */
    static String fingerprint(Path root) {
        def base = root.toAbsolutePath().normalize()
        def paths = entries(root)
        def digest = MessageDigest.getInstance('SHA-256')
        for (Path entry : paths.sort { a, b -> base.relativize(a).toString() <=> base.relativize(b).toString() }) {
            def attrs = Files.readAttributes(entry, BasicFileAttributes)
            String link = entry != base && Files.isSymbolicLink(entry) ? Files.readSymbolicLink(entry).toString() : ''
            String kind = Files.isDirectory(entry) ? 'directory' : 'file'
            String permissions = Files.getPosixFilePermissions(entry).collect { it.name() }.sort().join(',')
            for (String field : [base.relativize(entry).toString(), kind, link, permissions,
                                 Long.toString(attrs.size()),
                                 Long.toString(attrs.lastModifiedTime().toMillis())]) {
                digest.update(field.getBytes(StandardCharsets.UTF_8))
                digest.update((byte) 0)
            }
        }
        return digest.digest().encodeHex().toString()
    }

    /** Cached capture: reuse a previously computed content identity when the
     * stat-only fingerprint still matches, so relaunches and resumes do not
     * re-read every resource byte. The cache lives in {@code cacheDir} (one
     * JSON file per resource real path) plus an in-JVM memo keyed by real
     * path. Repeat captures within one launch skip even the fingerprint walk,
     * which the capture-through-completion immutability requirement already
     * forbids from changing. Cache failures fall back to a full capture;
     * results are identical either way.
     */
    static Map capture(Path root, Path cacheDir) {
        def real = root.toAbsolutePath().normalize().toRealPath()
        Map memo = MEMO.get(real.toString())
        if (memo != null) return memo
        String print = fingerprint(root)
        Path store = null
        if (cacheDir != null) {
            def key = MessageDigest.getInstance('SHA-256')
            key.update(real.toString().getBytes(StandardCharsets.UTF_8))
            store = cacheDir.resolve(key.digest().encodeHex().toString() + '.json')
            try {
                if (Files.isRegularFile(store)) {
                    def cached = new JsonSlurper().parse(store.toFile())
                    if (cached.fingerprint == print && cached.identity instanceof Map) {
                        MEMO.put(real.toString(), cached.identity)
                        return cached.identity
                    }
                }
            } catch (Exception ignored) {
                // Unreadable cache: fall through to a full capture.
            }
        }
        Map identity = capture(root)
        MEMO.put(real.toString(), identity)
        if (store != null) {
            try {
                Files.createDirectories(cacheDir)
                store.toFile().text = JsonOutput.toJson([fingerprint: print, identity: identity])
            } catch (Exception ignored) {
                // Best-effort cache; the identity above is authoritative.
            }
        }
        return identity
    }
}
