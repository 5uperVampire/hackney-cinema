package com.hackneycinema.app.data

import android.content.Context
import com.hackneycinema.app.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL

class CinemaRepository(private val context: Context) {

    private val prefs = context.getSharedPreferences("hackney_cinema_prefs", Context.MODE_PRIVATE)
    private val cacheFile = File(context.filesDir, "listings_cache.json")

    fun getFeedUrl(): String {
        val saved = prefs.getString(KEY_FEED_URL, null)?.trim()
        return if (!saved.isNullOrEmpty()) saved else BuildConfig.DEFAULT_DATA_URL
    }

    fun setFeedUrl(url: String) {
        val trimmed = url.trim()
        if (trimmed.isEmpty()) {
            prefs.edit().remove(KEY_FEED_URL).apply()
        } else {
            prefs.edit().putString(KEY_FEED_URL, trimmed).apply()
        }
    }

    fun getDefaultFeedUrl(): String = BuildConfig.DEFAULT_DATA_URL

    suspend fun loadCached(): ListingsFeed? = withContext(Dispatchers.IO) {
        if (!cacheFile.exists()) return@withContext null
        runCatching {
            val raw = cacheFile.readText(Charsets.UTF_8)
            parseListings(raw, getFeedUrl())
        }.getOrNull()
    }

    suspend fun fetchFresh(forceRefresh: Boolean = false): Result<ListingsFeed> = withContext(Dispatchers.IO) {
        runCatching {
            val baseUrl = getFeedUrl()
            val requestUrl = if (forceRefresh) {
                val sep = if (baseUrl.contains("?")) "&" else "?"
                "${baseUrl}${sep}_ts=${System.currentTimeMillis()}"
            } else {
                baseUrl
            }
            val conn = (URL(requestUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 12000
                readTimeout = 15000
                setRequestProperty("Cache-Control", "no-cache")
                setRequestProperty("Accept", "application/json")
            }
            try {
                val code = conn.responseCode
                if (code !in 200..299) {
                    throw IllegalStateException("Server returned HTTP $code")
                }
                val raw = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                val parsed = parseListings(raw, baseUrl)
                cacheFile.writeText(raw, Charsets.UTF_8)
                parsed
            } finally {
                conn.disconnect()
            }
        }
    }

    private fun parseListings(rawJson: String, feedUrl: String): ListingsFeed {
        val root = JSONObject(rawJson)
        val generatedAt = root.optString("generated_at", "").ifBlank { null }
        val status = root.optString("status", "ok")
        val attribution = root.optString("attribution", "")
        val attributionUrl = root.optString("attribution_url", "")
        val daysArr = root.optJSONArray("days") ?: JSONArray()

        val days = buildList {
            for (i in 0 until daysArr.length()) {
                val dObj = daysArr.getJSONObject(i)
                val cinemasArr = dObj.optJSONArray("cinemas") ?: JSONArray()
                val cinemas = buildList {
                    for (j in 0 until cinemasArr.length()) {
                        val cObj = cinemasArr.getJSONObject(j)
                        val filmsArr = cObj.optJSONArray("films") ?: JSONArray()
                        val films = buildList {
                            for (k in 0 until filmsArr.length()) {
                                val fObj = filmsArr.getJSONObject(k)
                                val stArr = fObj.optJSONArray("showtimes") ?: JSONArray()
                                val showtimes = buildList {
                                    for (m in 0 until stArr.length()) {
                                        val sObj = stArr.getJSONObject(m)
                                        val t = sObj.optString("time", "")
                                        if (t.isNotBlank()) {
                                            val rawFmt = sObj.optString("format", "")
                                            val soldOutFlag = sObj.optBoolean("sold_out", false) ||
                                                rawFmt.contains("sold out", ignoreCase = true)
                                            // Strip duplicate "Sold out" token from format so badge renders cleanly once
                                            val cleanedFmt = rawFmt
                                                .split("·")
                                                .map { it.trim() }
                                                .filter { it.isNotEmpty() && !it.equals("sold out", ignoreCase = true) }
                                                .joinToString(" · ")
                                            add(
                                                ShowtimeItem(
                                                    time = t,
                                                    format = cleanedFmt,
                                                    url = sObj.optString("url", ""),
                                                    soldOut = soldOutFlag
                                                )
                                            )
                                        }
                                    }
                                }.sortedBy { it.time }

                                val title = fObj.optString("title", "").trim()
                                val sortKey = fObj.optString("sort_key", "").ifBlank {
                                    stripLeadingArticle(title)
                                }
                                val posterRel = fObj.optString("poster", "").ifBlank { null }
                                val runtimeVal = if (fObj.isNull("runtime_mins")) null else fObj.optInt("runtime_mins", 0).takeIf { it > 0 }
                                if (title.isNotEmpty()) {
                                    add(
                                        FilmItem(
                                            title = title,
                                            sortKey = sortKey,
                                            posterUrl = resolveUrl(feedUrl, posterRel),
                                            certificate = fObj.optString("certificate", ""),
                                            runtimeMins = runtimeVal,
                                            url = fObj.optString("url", ""),
                                            showtimes = showtimes
                                        )
                                    )
                                }
                            }
                        }.sortedWith(compareBy({ it.sortKey }, { it.title.lowercase() }))

                        add(
                            CinemaDay(
                                id = cObj.optString("id", ""),
                                name = cObj.optString("name", ""),
                                subtitle = cObj.optString("subtitle", ""),
                                website = cObj.optString("website", ""),
                                source = cObj.optString("source", ""),
                                status = cObj.optString("status", "ok"),
                                error = if (cObj.isNull("error")) null else cObj.optString("error", "").ifBlank { null },
                                films = films
                            )
                        )
                    }
                }.sortedBy { stripLeadingArticle(it.name) }

                add(
                    DaySchedule(
                        date = dObj.optString("date", ""),
                        label = dObj.optString("label", ""),
                        shortDate = dObj.optString("short_date", ""),
                        cinemas = cinemas
                    )
                )
            }
        }

        return ListingsFeed(
            generatedAt = generatedAt,
            status = status,
            attribution = attribution,
            attributionUrl = attributionUrl,
            days = days,
            sourceUrl = feedUrl
        )
    }

    private fun resolveUrl(feedUrl: String, relative: String?): String? {
        if (relative.isNullOrBlank()) return null
        if (relative.startsWith("http://") || relative.startsWith("https://")) return relative
        return runCatching { URI(feedUrl).resolve(relative).toString() }.getOrNull()
    }

    private fun stripLeadingArticle(text: String): String {
        return text.trim()
            .replace(Regex("^(?i)(the|a|an)\\s+"), "")
            .lowercase()
    }

    companion object {
        private const val KEY_FEED_URL = "feed_url"
    }
}
