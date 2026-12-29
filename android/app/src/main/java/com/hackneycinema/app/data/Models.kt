package com.hackneycinema.app.data

data class ListingsFeed(
    val generatedAt: String?,
    val status: String,
    val attribution: String = "",
    val attributionUrl: String = "",
    val days: List<DaySchedule>,
    val sourceUrl: String
)

data class DaySchedule(
    val date: String,
    val label: String,
    val shortDate: String,
    val cinemas: List<CinemaDay>
)

data class CinemaDay(
    val id: String,
    val name: String,
    val subtitle: String,
    val website: String,
    val source: String = "",
    val status: String,
    val error: String?,
    val films: List<FilmItem>
)

data class FilmItem(
    val title: String,
    val sortKey: String,
    val posterUrl: String?,
    val certificate: String,
    val runtimeMins: Int?,
    val url: String,
    val showtimes: List<ShowtimeItem>
)

data class ShowtimeItem(
    val time: String,
    val format: String,
    val url: String,
    val soldOut: Boolean = false
)
