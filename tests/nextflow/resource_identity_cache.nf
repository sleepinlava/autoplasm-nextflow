nextflow.enable.dsl=2

/* Cached vs plain content-identity controls: the cached capture must return
 * the same identity as a full capture, memoize within the JVM, and persist a
 * per-resource cache file. Synthetic resources only.
 */
workflow {
    def ResourceIdentity = new GroovyClassLoader().parseClass(new File("${moduleDir}/../../lib/ResourceIdentity.groovy"))
    def root = file(params.root, checkIfExists: true)
    def cacheDir = file(params.cache_dir)
    def plain = ResourceIdentity.capture(root)
    def first = ResourceIdentity.capture(root, cacheDir)
    def second = ResourceIdentity.capture(root, cacheDir)
    println 'CACHE_CONTROL=' + groovy.json.JsonOutput.toJson([
        plain: plain, first: first, second: second,
        fingerprint: ResourceIdentity.fingerprint(root)])
}
