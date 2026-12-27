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
            // The individual video playlist does not necessarily contain
            // audio. The player's existing video-track selector can choose
            // 720p or another resolution from the intact master playlist.
            Log.i(TAG, "VOE: keeping HLS master with audio renditions")
            return listOf(m3u8)
        }

        var anyFound = false""")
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
        assertEquals(listOf(masterUrl), links.map { it.url })
        assertEquals(ExtractorLinkType.M3U8, links.single().type)
        assertEquals(headers, links.single().headers)
        assertEquals("https://example.org/", links.single().referer)
        assertEquals(Qualities.Unknown.value, links.single().quality)
        assertEquals(listOf("/a/b/voe-master.m3u8"), requestedPaths.toList())
    }

    @Test
    fun voeKeepsQualityLinksWhenAudioIsMuxed() = runBlocking {
        val masterUrl = "http://$host/a/b/voe-muxed.m3u8"
        val links = M3u8Helper2.generateM3u8PreservingAudio("Voe", masterUrl, "")
        assertEquals(setOf(720, 1080, Qualities.Unknown.value), links.map { it.quality }.toSet())
        assertTrue(links.any { it.url == masterUrl })
        assertTrue(links.any { it.url.endsWith("/720.m3u8") })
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
