package com.momonong.knowledgehub

import java.net.URI

internal object SitePolicy {
    const val OFFICIAL_HOME = "https://momonong.me/knowledge/"
    const val APK_DOWNLOAD = "${OFFICIAL_HOME}knowledge-hub.apk"
    const val OWNER_SETTINGS = "${OFFICIAL_HOME}settings/"
    private const val SITE_HOST = "momonong.me"
    private const val MVP_AUTHORITY = "127.0.0.1:18764"
    val PATH_PREFIX = if (BuildConfig.MVP_PREVIEW) "" else "/knowledge"
    val ORIGIN = if (BuildConfig.MVP_PREVIEW) "http://$MVP_AUTHORITY" else "https://$SITE_HOST"
    val HOME = "$ORIGIN$PATH_PREFIX/"
    val MANAGE = "${HOME}manage"
    private val itemPath = Regex("$PATH_PREFIX/items/[1-9][0-9]{0,18}")
    private val itemVersion = Regex("version=[1-9][0-9]{0,18}")
    private val anchor = Regex("(?:[A-Za-z0-9_.:~!-]|%[0-9A-Fa-f]{2})+")
    private val siteIcons = Regex("/sites/_icons/v1/knowledge(?:\\.(?:ico|svg)|-180\\.png)")
    private val navigationPages = setOf(HOME + "reading", HOME + "library", MANAGE)

    fun allowsSite(url: String): Boolean {
        val uri = if (BuildConfig.MVP_PREVIEW) {
            parseUri(url)?.takeIf { it.scheme == "http" && it.rawAuthority == MVP_AUTHORITY }
        } else {
            httpsUri(url)?.takeIf { it.host.equals(SITE_HOST, ignoreCase = true) }
        } ?: return false
        val path = uri.rawPath
        val section = path.removePrefix(PATH_PREFIX).trimStart('/').substringBefore('/')
        return (path == PATH_PREFIX || path.startsWith("$PATH_PREFIX/")) &&
            section != "settings" &&
            '%' !in path && path.split('/').none { it == "." || it == ".." || it == "export.json" }
    }

    fun allowsResource(url: String): Boolean {
        if (allowsSite(url)) return true
        if (BuildConfig.MVP_PREVIEW) return false
        val uri = httpsUri(url) ?: return false
        return uri.host.equals(SITE_HOST, ignoreCase = true) && siteIcons.matches(uri.rawPath)
    }

    fun isHome(url: String): Boolean = allowsSite(url) && URI(url).rawPath == "$PATH_PREFIX/"

    fun readerDestination(url: String): ReaderDestination? {
        if (!allowsSite(url)) return null
        val path = URI(url).rawPath
        return when {
            path == PATH_PREFIX || path == "$PATH_PREFIX/" -> ReaderDestination.TODAY
            path == "$PATH_PREFIX/reading" -> ReaderDestination.CONTINUE
            path == "$PATH_PREFIX/library" || path.startsWith("$PATH_PREFIX/library/") -> ReaderDestination.LIBRARY
            else -> null
        }
    }

    fun resumableUrl(url: String): String? = when {
        isHome(url) -> HOME
        url in navigationPages -> url
        isFixedArticle(url) -> url
        else -> null
    }

    fun isFixedPdf(url: String): Boolean {
        if (!allowsSite(url)) return false
        val uri = URI(url)
        return uri.rawPath.endsWith("/pdf") && itemPath.matches(uri.rawPath.removeSuffix("/pdf")) &&
            itemVersion.matches(uri.rawQuery.orEmpty())
    }

    fun externalNavigation(url: String, userGesture: Boolean): String? {
        if (BuildConfig.MVP_PREVIEW || !userGesture) return null
        if (url == OWNER_SETTINGS) return url
        val uri = httpsUri(url) ?: return null
        return url.takeUnless { uri.host.equals(SITE_HOST, ignoreCase = true) }
    }

    internal fun isFixedArticle(url: String): Boolean {
        if (!allowsSite(url)) return false
        val uri = URI(url)
        val fragment = uri.rawFragment
        return itemPath.matches(uri.rawPath) && itemVersion.matches(uri.rawQuery.orEmpty()) &&
            (fragment == null || (fragment.length <= 240 && anchor.matches(fragment) && uri.fragment.none { it.isWhitespace() || it.isISOControl() }))
    }

    private fun httpsUri(url: String): URI? {
        val uri = parseUri(url) ?: return null
        val host = uri.host ?: return null
        val expectedAuthority = if (uri.port == 443) "$host:443" else host
        if (!uri.scheme.equals("https", ignoreCase = true) || host.endsWith('.') || uri.rawUserInfo != null ||
            uri.port !in listOf(-1, 443) || !uri.rawAuthority.equals(expectedAuthority, ignoreCase = true)) return null
        return uri
    }

    private fun parseUri(url: String): URI? {
        if (url.length !in 1..4096 || url.any { it.isWhitespace() || it.isISOControl() || it == '\\' }) return null
        return try { URI(url) } catch (_: java.net.URISyntaxException) { null }
    }
}
