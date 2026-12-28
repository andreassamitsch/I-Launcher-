#!/usr/bin/env python3
"""Preserve VOE HLS audio renditions without changing the public plugin API."""
from pathlib import Path
import sys


def replace_once(path: Path, old: str, new: str) -> None:
    source = path.read_text(encoding="utf-8")
    if source.count(old) != 1:
        raise RuntimeError(f"{path}: expected exactly one VOE audio patch anchor: {old[:120]}")
    path.write_text(source.replace(old, new, 1), encoding="utf-8")


def main(root: Path) -> None:
    base = root / "library/src/commonMain/kotlin/com/lagradost/cloudstream3"
    helper = base / "utils/M3u8Helper.kt"
    # Preserve the signatures used by already installed extensions.
    replace_once(helper, """    ): List<ExtractorLink> {
        return m3u8Generation(
            M3u8Helper.M3u8Stream(
                streamUrl = streamUrl,
                quality = quality,
                headers = headers,
            ), true
        )
            .map { stream ->""", """    ): List<ExtractorLink> =
        generateLinks(source, streamUrl, referer, quality, headers, name, false)

    // VOE can put audio in a separate HLS rendition. Keep the master in
    // this case so Media3 can select both the video and the audio.
    internal suspend fun generateM3u8PreservingAudio(
        source: String,
        streamUrl: String,
        referer: String,
        headers: Map<String, String> = mapOf(),
    ): List<ExtractorLink> =
        generateLinks(source, streamUrl, referer, null, headers, source, true)

    private suspend fun generateLinks(
        source: String,
        streamUrl: String,
        referer: String,
        quality: Int?,
        headers: Map<String, String>,
        name: String,
        preserveAudioGroups: Boolean,
    ): List<ExtractorLink> {
        return m3u8GenerationInternal(
            M3u8Helper.M3u8Stream(
                streamUrl = streamUrl,
                quality = quality,
                headers = headers,
            ), true, preserveAudioGroups
        )
            .map { stream ->""")
    replace_once(helper, """        returnThis: Boolean = true
    ): List<M3u8Helper.M3u8Stream> {
        val list = mutableListOf<M3u8Helper.M3u8Stream>()""", """        returnThis: Boolean = true
    ): List<M3u8Helper.M3u8Stream> = m3u8GenerationInternal(m3u8, returnThis, false)

    private suspend fun m3u8GenerationInternal(
        m3u8: M3u8Helper.M3u8Stream,
        returnThis: Boolean,
        preserveAudioGroups: Boolean,
    ): List<M3u8Helper.M3u8Stream> {
        val list = mutableListOf<M3u8Helper.M3u8Stream>()""")
    replace_once(helper, """        val parsed = HlsPlaylistParser.parse(m3u8.streamUrl, response)

        var anyFound = false""", """        val parsed = HlsPlaylistParser.parse(m3u8.streamUrl, response)

        if (preserveAudioGroups && parsed != null &&
            (parsed.audios.any { it.url != null } ||
                parsed.variants.any { it.audioGroupId != null })
        ) {
            // Each selectable resolution keeps the full master URL. Video
            // selection happens inside Media3, never by dropping audio groups.
            val heights = parsed.variants
                .filterNot { it.isTrickPlay() }
                .map { it.format.height }
                .filter { it > 0 }
                .distinct()
            Log.i(TAG, "VOE: keeping HLS master; selectable heights=$heights")
            return heights.map { m3u8.copy(quality = it) } + m3u8
        }

        var anyFound = false""")
    replace_once(helper, """                    this.headers = stream.headers
                }""", """                    this.headers = stream.headers
                    if (preserveAudioGroups && stream.streamUrl == streamUrl) {
                        this.bridgeHlsPreferredHeight = stream.quality?.takeIf { it > 0 }
                    }
                }""")
    # Keep the existing constructor, serialization, and extension signatures.
    # This is local playback metadata, not extractorData or a URL modification.
    extractor = base / "utils/ExtractorApi.kt"
    replace_once(extractor, """    @Transient private var videoSize: Long? = null""", """    @Transient private var videoSize: Long? = null

    /** Requested height for a bridge link that retains the complete HLS master. */
    @Transient var bridgeHlsPreferredHeight: Int? = null

    /** Distinguish resolution choices sharing one master; normal links remain URL-deduped. */
    fun bridgePlaybackKey(): Pair<String, Int?> = url to bridgeHlsPreferredHeight""")

    player = root / "app/src/main/java/com/lagradost/cloudstream3/ui/player"
    repo_generator = player / "RepoLinkGenerator.kt"
    replace_once(repo_generator, "val currentLinksUrls = ConcurrentHashMap.newKeySet<String>()",
                 "val currentLinksUrls = ConcurrentHashMap.newKeySet<Pair<String, Int?>>()")
    replace_once(repo_generator, "currentLinksUrls.add(link.url)\n",
                 "currentLinksUrls.add(link.bridgePlaybackKey())\n")
    replace_once(repo_generator, "!currentLinksUrls.add(link.url)",
                 "!currentLinksUrls.add(link.bridgePlaybackKey())")

    exo = player / "CS3IPlayer.kt"
    replace_once(exo, """        onlineSource: HttpDataSource.Factory? = null,
    ) {
        Log.i(TAG, "loadExo")""", """        onlineSource: HttpDataSource.Factory? = null,
        bridgePreferredHeight: Int? = null,
    ) {
        Log.i(TAG, "loadExo")""")
    replace_once(exo, """            event(PlayerAttachedEvent(exoPlayer))
            exoPlayer?.prepare()""", """            // Apply the source's requested resolution before preparing Media3.
            // Audio and subtitle renditions remain part of the original master.
            bridgePreferredHeight?.takeIf { it > 0 }?.let { height ->
                exoPlayer?.let { player ->
                    player.trackSelectionParameters = player.trackSelectionParameters
                        .buildUpon()
                        .setMinVideoSize(0, height)
                        .setMaxVideoSize(Int.MAX_VALUE, height)
                        .build()
                    Log.i(TAG, "VOE: requested HLS video height=$height")
                }
            }
            event(PlayerAttachedEvent(exoPlayer))
            exoPlayer?.prepare()""")
    replace_once(exo, """                audioSources = audioSources,
                onlineSource = onlineSourceFactory
            )""", """                audioSources = audioSources,
                onlineSource = onlineSourceFactory,
                bridgePreferredHeight = link.bridgeHlsPreferredHeight
            )""")
    # The existing explicit track override can change resolution. If there is
    # no usable track ID, remove our minimum before applying the normal limit.
    replace_once(exo, """            ?.setMaxVideoSize(width, height)
            ?.build()""", """            ?.setMinVideoSize(0, 0)
            ?.setMaxVideoSize(width, height)
            ?.build()""")

    voe = base / "extractors/Voe.kt"
    replace_once(voe, "import com.lagradost.cloudstream3.utils.M3u8Helper\n",
                 "import com.lagradost.cloudstream3.utils.M3u8Helper2\n")
    replace_once(voe, "            M3u8Helper.generateM3u8(\n",
                 "            M3u8Helper2.generateM3u8PreservingAudio(\n")

    test = root / "library/src/jvmTest/kotlin/com/lagradost/cloudstream3/utils/M3u8HelperTest.kt"
    replace_once(test, '                "/a/b/encrypted.m3u8" -> playlist(key = "/keys/k.bin").encodeToByteArray()\n',
                 """                "/a/b/encrypted.m3u8" -> playlist(key = "/keys/k.bin").encodeToByteArray()
                "/a/b/voe-master.m3u8" -> master(separateAudio = true).encodeToByteArray()
                "/a/b/voe-muxed.m3u8" -> master(separateAudio = false).encodeToByteArray()
""")
    replace_once(test, "    private fun playlist(key: String?): String = buildString {",
                 r'''    private fun master(separateAudio: Boolean): String = buildString {
        appendLine("#EXTM3U")
        appendLine("#EXT-X-VERSION:3")
        if (separateAudio) {
            appendLine("#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID=\"audio\",NAME=\"Deutsch\",DEFAULT=YES,AUTOSELECT=YES,URI=\"audio.m3u8\"")
        }
        val audioGroup = if (separateAudio) ",AUDIO=\"audio\"" else ""
        appendLine("#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720,CODECS=\"avc1.64001f,mp4a.40.2\"$audioGroup")
        appendLine("720.m3u8")
        appendLine("#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1920x1080,CODECS=\"avc1.640028,mp4a.40.2\"$audioGroup")
        appendLine("1080.m3u8")
    }

    @Test
    fun voePreservesMasterWithSeparateAudio() = runBlocking {
        val masterUrl = "http://$host/a/b/voe-master.m3u8"
        val headers = mapOf("Origin" to "https://example.org")
        val links = M3u8Helper2.generateM3u8PreservingAudio("Voe", masterUrl, "https://example.org/", headers)
        assertEquals(3, links.size)
        assertEquals(setOf(masterUrl), links.map { it.url }.toSet())
        assertEquals(setOf(720, 1080, Qualities.Unknown.value), links.map { it.quality }.toSet())
        assertEquals(setOf(720, 1080, null), links.map { it.bridgeHlsPreferredHeight }.toSet())
        assertEquals(3, links.map { it.bridgePlaybackKey() }.distinct().size)
        links.forEach { link ->
            assertEquals(ExtractorLinkType.M3U8, link.type)
            assertEquals(headers, link.headers)
            assertEquals("https://example.org/", link.referer)
            assertEquals(link.quality.takeUnless { it == Qualities.Unknown.value }, link.bridgeHlsPreferredHeight)
        }
        assertEquals(listOf("/a/b/voe-master.m3u8"), requestedPaths.toList())
    }

    @Test
    fun voeKeepsQualityLinksWhenAudioIsMuxed() = runBlocking {
        val masterUrl = "http://$host/a/b/voe-muxed.m3u8"
        val links = M3u8Helper2.generateM3u8PreservingAudio("Voe", masterUrl, "")
        assertEquals(setOf(720, 1080, Qualities.Unknown.value), links.map { it.quality }.toSet())
        assertTrue(links.any { it.url == masterUrl })
        assertTrue(links.any { it.url.endsWith("/720.m3u8") })
        assertTrue(links.all { it.bridgeHlsPreferredHeight == null })
    }

    @Test
    fun ordinaryProviderKeepsExistingLinkGeneration() = runBlocking {
        val masterUrl = "http://$host/a/b/voe-master.m3u8"
        val links = M3u8Helper.generateM3u8("Other", masterUrl, "")
        assertTrue(links.any { it.url.endsWith("/720.m3u8") })
        assertTrue(links.any { it.url == masterUrl })
    }

    @Test
    fun voeKeepsDirectMediaPlaylist() = runBlocking {
        val mediaUrl = "http://$host/a/b/index.m3u8"
        val links = M3u8Helper2.generateM3u8PreservingAudio("Voe", mediaUrl, "")
        assertEquals(listOf(mediaUrl), links.map { it.url })
    }

    private fun playlist(key: String?): String = buildString {''')


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
