package com.lagradost.cloudstream3

import org.junit.Assert.assertEquals
import org.junit.Test

class ILauncherWatchNextResumeTest {
    @Test fun sameTicketSurvivesReloadButDispatchesOnce() {
        val gate = ILauncherWatchNextResume.ResumeGate()
        gate.register("a")
        assertEquals(true, gate.isPending("a"))
        assertEquals(true, gate.isPending("a"))
        assertEquals(true, gate.claim("a"))
        assertEquals(false, gate.claim("a"))
        assertEquals(false, gate.isPending("a"))
    }

    @Test fun supersededRequestCannotClaim() {
        val gate = ILauncherWatchNextResume.ResumeGate()
        gate.register("a")
        gate.register("b")
        assertEquals(false, gate.claim("a"))
        assertEquals(true, gate.claim("b"))
    }

    @Test fun exactPercyJacksonEpisodeIsSelected() {
        val rows = listOf(
            ILauncherWatchNextResume.Coordinate(-505390427, 1, 1),
            ILauncherWatchNextResume.Coordinate(-505390429, 1, 3),
            ILauncherWatchNextResume.Coordinate(-505290429, 2, 3),
        )
        assertEquals(-505390429, ILauncherWatchNextResume.select(rows, -505390429, 1, 3))
        assertEquals(-505390429, ILauncherWatchNextResume.select(rows, 123, 1, 3))
        assertEquals(-505390429, ILauncherWatchNextResume.select(rows, -505290429, 1, 3))
        assertEquals(null, ILauncherWatchNextResume.select(rows, 123, 1, 4))
        assertEquals(null, ILauncherWatchNextResume.select(rows, 123, null, 3))
    }

    @Test fun onlyExactOnlineSeriesEpisodesCanSwitchProvider() {
        assertEquals(true, ILauncherWatchNextResume.eligible(TvType.TvSeries, false, 4, 10))
        assertEquals(false, ILauncherWatchNextResume.eligible(TvType.TvSeries, true, 4, 10))
        assertEquals(false, ILauncherWatchNextResume.eligible(TvType.TvSeries, false, null, 10))
        assertEquals(false, ILauncherWatchNextResume.eligible(TvType.Movie, false, 4, 10))
    }

    @Test fun transferUsesKnownPositionWithoutOverwritingNewerHistory() {
        val source = com.lagradost.cloudstream3.utils.DataStoreHelper.PosDur(120_000L, 1_800_000L)
        val target = com.lagradost.cloudstream3.utils.DataStoreHelper.PosDur(180_000L, 1_800_000L)
        assertEquals(source, ILauncherWatchNextResume.transferPosition(source, null, 0, 0))
        assertEquals(source, ILauncherWatchNextResume.transferPosition(source, target, 300, 200))
        assertEquals(null, ILauncherWatchNextResume.transferPosition(source, target, 100, 200))
        assertEquals(null, ILauncherWatchNextResume.transferPosition(source, target, 300, 0))
        assertEquals(null, ILauncherWatchNextResume.transferPosition(null, target, 300, 200))
        assertEquals(null, ILauncherWatchNextResume.transferPosition(source.copy(position = source.duration), null, 0, 0))
    }

    @Test fun ambiguousCoordinateDoesNotStartWrongEpisode() {
        val rows = listOf(
            ILauncherWatchNextResume.Coordinate(100, 1, 3),
            ILauncherWatchNextResume.Coordinate(200, 1, 3),
        )
        assertEquals(null, ILauncherWatchNextResume.select(rows, 300, 1, 3))
        assertEquals(200, ILauncherWatchNextResume.select(rows, 200, 1, 3))
    }
}
