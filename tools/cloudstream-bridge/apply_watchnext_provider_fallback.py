#!/usr/bin/env python3
"""Watch Next: fail over verified online series episodes without changing the native happy path."""
from pathlib import Path
import sys


def patch(path, old, new):
    source = path.read_text(encoding="utf-8")
    if source.count(old) != 1:
        raise RuntimeError(f"{path}: expected exactly one fallback anchor {old[:120]}")
    path.write_text(source.replace(old, new, 1), encoding="utf-8")


def main(root):
    base = root / "app/src/main/java/com/lagradost/cloudstream3"
    bridge = base / "ILauncherDirectPlay.kt"
    vm = base / "ui/result/ResultViewModel2.kt"
    patch(bridge, "    private fun prepareMovie(response: LoadResponse): PreparedPlayback? {", '''
    // This entry point only runs after a native Watch Next provider failure. It never
    // starts a second episode for a successfully claimed native resume ticket.
    internal fun resumeAfterProviderFailure(
        activity: FragmentActivity,
        card: com.lagradost.cloudstream3.utils.DataStoreHelper.ResumeWatchingResult,
        launchToken: Long,
        account: String,
    ) {
        val season = card.season ?: return
        val episode = card.episode ?: return
        val parent = card.parentId ?: return
        val loading = ILauncherBridgeLoading.show(activity, "Alternativer Anbieter wird gesucht …")
        fun valid(): Boolean = !loading.isCancelled() && !activity.isFinishing && !activity.isDestroyed &&
            account == com.lagradost.cloudstream3.utils.DataStoreHelper.currentAccount.toString() &&
            ILauncherBridgeNavigation.isCurrentExternalLaunch(launchToken)
        ioSafe {
            try {
                if (!valid()) return@ioSafe
                val identity = ILauncherSeriesIdentity.cachedIdentity(parent, card.apiName)
                // Never transfer history or automatically merge a same-name remake.
                if (identity == null) {
                    Log.i(TAG, "resume fallback requires verified series identity")
                    if (valid()) fallbackToSearch(activity, card.name, launchToken)
                    return@ioSafe
                }
                val request = Request(
                    title = card.name, originalTitle = null, year = null,
                    kind = MediaKind.Episode, season = season, episode = episode,
                    tmdbId = identity.tmdb?.toIntOrNull(), tmdbEpisodeId = null,
                    imdbId = identity.imdb, providerSelection = ProviderSelection.Automatic,
                )
                val providers = awaitProviders(activity, request, loading, launchToken).first
                if (!valid()) return@ioSafe
                for (api in orderProviders(activity, providers, request).filterNot { it.name == card.apiName }) {
                    if (!valid()) return@ioSafe
                    loading.update("Prüfe ${api.name} …")
                    try {
                        val response = resolveProvider(api, request)?.response as? TvSeriesLoadResponse ?: continue
                        if (!valid() || response.type != TvType.TvSeries) continue
                        val display = response.seasonNames?.associate { it.season to it.displaySeason }.orEmpty()
                        val exactCount = response.episodes.count {
                            it.season?.let { raw -> display[raw] ?: raw } == season && it.episode == episode
                        }
                        if (exactCount != 1) continue
                        val targetParent = response.getId()
                        ILauncherSeriesIdentity.remember(targetParent, response)
                        if (ILauncherSeriesIdentity.cachedIdentity(targetParent, response.apiName) == null) {
                            ILauncherSeriesIdentity.resolveMissing(targetParent, response)
                        }
                        val targetIdentity = ILauncherSeriesIdentity.cachedIdentity(targetParent, response.apiName)
                        if (targetIdentity == null || !identity.matches(targetIdentity) || !valid()) continue
                        val prepared = preparePlayback(response, request) ?: continue
                        val selected = prepared.generator.videos.getOrNull(prepared.index) ?: continue
                        if (selected.season != season || selected.episode != episode) continue
                        loading.update("Wiedergabe über ${api.name} wird geprüft …")
                        if (!hasPlayableLinks(prepared) || !valid()) continue
                        val store = com.lagradost.cloudstream3.utils.DataStoreHelper
                        val sourceTime = store.getLastWatched(parent)?.takeIf { it.episodeId == card.id }?.updateTime ?: 0L
                        val targetTime = store.getLastWatched(targetParent)?.takeIf { it.episodeId == selected.id }?.updateTime ?: 0L
                        val position = ILauncherWatchNextResume.transferPosition(
                            store.getViewPos(card.id), store.getViewPos(selected.id), sourceTime, targetTime
                        )
                        if (!valid()) return@ioSafe
                        // Only the position is seeded; native playback remains responsible for
                        // resume-pointer publication and existing verified series deduplication.
                        if (card.id != selected.id && position != null) {
                            store.setViewPos(selected.id, position.position, position.duration)
                        }
                        Log.i(TAG, "resume fallback verified provider=${prepared.providerName} season=$season episode=$episode")
                        loading.dismiss()
                        launchPreparedPlayback(activity, prepared, launchToken)
                        if (valid()) rememberLastProvider(activity, request, prepared.providerName)
                        return@ioSafe
                    } catch (cancel: kotlinx.coroutines.CancellationException) {
                        throw cancel
                    } catch (error: Exception) {
                        Log.w(TAG, "resume fallback candidate failed provider=${api.name} type=${error.javaClass.simpleName}")
                    }
                }
                if (valid()) {
                    Log.i(TAG, "resume fallback no verified playable episode")
                    fallbackToSearch(activity, card.name, launchToken)
                }
            } finally {
                loading.dismiss()
            }
        }
    }

    internal suspend fun hasNativeResumeLinks(generator: RepoLinkGenerator, index: Int): Boolean =
        kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val item = generator.videos.getOrNull(index) ?: return@withContext false
            try {
                hasPlayableLinks(PreparedPlayback(generator, index, hashMapOf(), item.apiName))
            } catch (cancel: kotlinx.coroutines.CancellationException) {
                throw cancel
            } catch (_: Exception) {
                false
            }
        }

    private fun prepareMovie(response: LoadResponse): PreparedPlayback? {''')
    # Native result failures preserve their normal error UI; a valid bridge ticket
    # additionally launches the provider fallback exactly once.
    patch(vm, """            if (api == null) {
                _page.postValue(
                    Resource.Failure(
                        false,
                        "This provider does not exist"
                    )
                )
                return@ioSafe
            }""", """            if (api == null) {
                _page.postValue(
                    Resource.Failure(
                        false,
                        "This provider does not exist"
                    )
                )
                if (isActive) com.lagradost.cloudstream3.ILauncherWatchNextResume.providerFailed(activity, autostart?.bridgeResumeTicket)
                return@ioSafe
            }""")
    patch(vm, """                if (validUrlResource is Resource.Failure) {
                    _page.postValue(validUrlResource)
                }""", """                if (validUrlResource is Resource.Failure) {
                    _page.postValue(validUrlResource)
                    if (isActive) com.lagradost.cloudstream3.ILauncherWatchNextResume.providerFailed(activity, autostart?.bridgeResumeTicket)
                }""")
    patch(vm, """            when (val data = repo.load(validUrl)) {
                is Resource.Failure -> {
                    _page.postValue(data)
                }""", """            when (val data = repo.load(validUrl)) {
                is Resource.Failure -> {
                    _page.postValue(data)
                    if (isActive) com.lagradost.cloudstream3.ILauncherWatchNextResume.providerFailed(activity, autostart?.bridgeResumeTicket)
                }""")
    patch(vm, """                if (!resume.claim(ticket)) return@launchSafe
                Log.i("ILauncherWatchNextResume", "autostart dispatch""", """                if (action == ACTION_PLAY_EPISODE_IN_PLAYER && resume.canFallback(ticket)) {
                    val currentGenerator = generator ?: return@launchSafe
                    val index = currentGenerator.videos.indexOfFirst { it.id == episode.id }
                    if (index < 0) return@launchSafe
                    val playable = com.lagradost.cloudstream3.ILauncherDirectPlay.hasNativeResumeLinks(currentGenerator, index)
                    if (!resume.isPending(ticket)) return@launchSafe
                    if (!playable) {
                        resume.providerFailed(activity, ticket)
                        return@launchSafe
                    }
                }
                if (!resume.claim(ticket)) return@launchSafe
                Log.i("ILauncherWatchNextResume", "autostart dispatch""")
    # Keep waiting for a not-yet-built catalogue; a completed catalogue missing the
    # requested coordinate cannot be used to guess an episode.
    patch(vm, """                    Log.w("ILauncherWatchNextResume", "autostart target missing id=${autostart.id} season=${autostart.season} episode=${autostart.episode} catalogue=${all.size}")
                    return@launchSafe""", """                    Log.w("ILauncherWatchNextResume", "autostart target missing id=${autostart.id} season=${autostart.season} episode=${autostart.episode} catalogue=${all.size}")
                    if (all.isNotEmpty() && generator != null) resume.providerFailed(activity, ticket)
                    return@launchSafe""")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
