package com.momonong.knowledgehub

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MvpSitePolicyTest {
    @Test fun todayAndVersionedReadingUseTheLocalServiceRoot() {
        assertEquals("http://127.0.0.1:18764/", ReaderDestination.TODAY.url)
        assertEquals("http://127.0.0.1:18764/reading", ReaderDestination.CONTINUE.url)
        assertEquals("http://127.0.0.1:18764/library", ReaderDestination.LIBRARY.url)
        assertEquals(ReaderDestination.TODAY, SitePolicy.readerDestination("http://127.0.0.1:18764/"))
        val article = "http://127.0.0.1:18764/items/6?version=6#kh-visual-S3"
        assertEquals(article, SitePolicy.resumableUrl(article))
        assertTrue(SitePolicy.allowsResource("http://127.0.0.1:18764/items/6/followup?version=6"))
    }

    @Test fun previewKeepsProductionAndEveryOtherOriginOutsideTheApp() {
        for (url in listOf(
            "https://momonong.me/knowledge/", "https://arxiv.org/abs/2611.27734v1",
            "http://localhost:18764/", "http://127.0.0.1/", "http://127.0.0.1:18765/",
            "https://127.0.0.1:18764/", "http://127.0.0.1:018764/", "http://other@127.0.0.1:18764/",
            "http://127.0.0.1:18764/settings/", "http://127.0.0.1:18764/%65xport.json",
        )) {
            assertFalse(url, SitePolicy.allowsResource(url))
            assertNull(url, SitePolicy.externalNavigation(url, userGesture = true))
        }
    }
}
