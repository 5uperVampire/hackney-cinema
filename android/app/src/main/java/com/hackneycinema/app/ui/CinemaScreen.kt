package com.hackneycinema.app.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import coil.compose.SubcomposeAsyncImage
import com.hackneycinema.app.data.CinemaDay
import com.hackneycinema.app.data.CinemaRepository
import com.hackneycinema.app.data.DaySchedule
import com.hackneycinema.app.data.FilmItem
import com.hackneycinema.app.data.ListingsFeed
import com.hackneycinema.app.data.ShowtimeItem
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

private val LONDON_ZONE: ZoneId = ZoneId.of("Europe/London")
private const val DEFAULT_RUNTIME_MINS = 120L

private val SoldOutBg = Color(0xFF3E1C22)
private val SoldOutBorder = Color(0xFFD96B6B)
private val SoldOutText = Color(0xFFFF9B9B)
private val StartedBg = Color(0xFF3D2E14)
private val StartedAccent = Color(0xFFF2B84B)

private enum class ScreeningState {
    UPCOMING,
    STARTED,
    FINISHED
}

private fun getScreeningState(
    dateIso: String,
    timeHHmm: String,
    runtimeMins: Int?,
    nowLondon: ZonedDateTime
): ScreeningState {
    return try {
        val screeningDate = LocalDate.parse(dateIso)
        val screeningTime = LocalTime.parse(timeHHmm)
        val start = ZonedDateTime.of(screeningDate, screeningTime, LONDON_ZONE)
        val duration = (runtimeMins?.toLong() ?: DEFAULT_RUNTIME_MINS).coerceIn(30L, 420L)
        val end = start.plusMinutes(duration)
        when {
            nowLondon.isBefore(start) -> ScreeningState.UPCOMING
            nowLondon.isBefore(end) -> ScreeningState.STARTED
            else -> ScreeningState.FINISHED
        }
    } catch (_: Exception) {
        ScreeningState.UPCOMING
    }
}

@Composable
fun HackneyCinemaScreen(repository: CinemaRepository) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val listState = rememberLazyListState()

    var feed by remember { mutableStateOf<ListingsFeed?>(null) }
    var selectedDayIndex by remember { mutableIntStateOf(0) }
    var isLoading by remember { mutableStateOf(true) }
    var errorMessage by remember { mutableStateOf<String?>(null) }
    var showSettings by remember { mutableStateOf(false) }
    var nowLondon by remember { mutableStateOf(ZonedDateTime.now(LONDON_ZONE)) }

    // Keep Started / Finished badges live while the app stays open
    LaunchedEffect(Unit) {
        while (true) {
            delay(30_000L)
            nowLondon = ZonedDateTime.now(LONDON_ZONE)
        }
    }

    fun pickDefaultDayIndex(days: List<DaySchedule>): Int {
        val todayIso = ZonedDateTime.now(LONDON_ZONE).toLocalDate().toString()
        val match = days.indexOfFirst { it.date == todayIso }
        return if (match >= 0) match else 0
    }

    fun refresh(force: Boolean) {
        scope.launch {
            isLoading = true
            errorMessage = null
            repository.fetchFresh(forceRefresh = force)
                .onSuccess { fresh ->
                    val hadFeed = feed != null
                    feed = fresh
                    nowLondon = ZonedDateTime.now(LONDON_ZONE)
                    if (!hadFeed || selectedDayIndex >= fresh.days.size) {
                        selectedDayIndex = pickDefaultDayIndex(fresh.days)
                    }
                }
                .onFailure { err ->
                    errorMessage = err.message ?: "Could not reach data feed."
                }
            isLoading = false
        }
    }

    LaunchedEffect(Unit) {
        val cached = repository.loadCached()
        if (cached != null) {
            feed = cached
            selectedDayIndex = pickDefaultDayIndex(cached.days)
            isLoading = false
        }
        refresh(force = false)
    }

    LaunchedEffect(selectedDayIndex) {
        nowLondon = ZonedDateTime.now(LONDON_ZONE)
        listState.scrollToItem(0)
    }

    val (updatedText, isStale) = remember(feed?.generatedAt, nowLondon.minute) {
        formatUpdatedLabel(feed?.generatedAt)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(AppChromeBg)
            .statusBarsPadding()
            .navigationBarsPadding()
    ) {
        // Top header bar
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(AppChromeBg)
                .padding(start = 16.dp, end = 6.dp, top = 12.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = "Hackney Cinema",
                    color = AppChromeText,
                    fontSize = 22.sp,
                    fontWeight = FontWeight.Bold,
                    letterSpacing = (-0.3).sp
                )
                Text(
                    text = updatedText,
                    color = if (isStale) StaleAmber else AppChromeMuted,
                    fontSize = 12.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
            if (isLoading) {
                CircularProgressIndicator(
                    modifier = Modifier
                        .padding(end = 12.dp)
                        .size(20.dp),
                    strokeWidth = 2.dp,
                    color = CinemaPalettes.Castle.accent
                )
            } else {
                IconButton(onClick = { refresh(force = true) }) {
                    Icon(
                        imageVector = Icons.Filled.Refresh,
                        contentDescription = "Refresh listings",
                        tint = AppChromeText
                    )
                }
            }
            IconButton(onClick = { showSettings = true }) {
                Icon(
                    imageVector = Icons.Filled.Settings,
                    contentDescription = "Feed settings",
                    tint = AppChromeMuted
                )
            }
        }

        if (errorMessage != null) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xFF4A2C14))
                    .padding(horizontal = 16.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "Refresh failed: $errorMessage",
                    color = Color(0xFFFFDFB5),
                    fontSize = 12.sp,
                    modifier = Modifier.weight(1f)
                )
            }
        }

        val currentFeed = feed
        if (currentFeed == null || currentFeed.days.isEmpty()) {
            EmptyState(
                isLoading = isLoading,
                status = currentFeed?.status,
                feedUrl = repository.getFeedUrl(),
                onRefresh = { refresh(force = true) }
            )
        } else {
            DaySelectorRow(
                days = currentFeed.days,
                selectedIndex = selectedDayIndex,
                onSelect = { selectedDayIndex = it }
            )

            val activeDay = currentFeed.days.getOrNull(selectedDayIndex) ?: currentFeed.days.first()

            val dayHasStartedOrFinished = remember(activeDay, nowLondon.minute, nowLondon.hour, nowLondon.dayOfMonth) {
                activeDay.cinemas.any { c ->
                    c.films.any { f ->
                        f.showtimes.any { s ->
                            getScreeningState(activeDay.date, s.time, f.runtimeMins, nowLondon) != ScreeningState.UPCOMING
                        }
                    }
                }
            }

            if (dayHasStartedOrFinished) {
                StatusLegendRow(nowLondon = nowLondon)
            }

            // Vertical scroll through the 4 cinemas alphabetically (ignoring 'The')
            LazyColumn(
                state = listState,
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(bottom = 24.dp)
            ) {
                items(activeDay.cinemas, key = { "${activeDay.date}_${it.id}" }) { cinema ->
                    CinemaSection(
                        dayDateIso = activeDay.date,
                        cinema = cinema,
                        nowLondon = nowLondon,
                        onOpenUrl = { url -> openExternalUrl(context, url) }
                    )
                }

                item(key = "attribution_footer") {
                    AttributionFooter(
                        attribution = currentFeed.attribution,
                        attributionUrl = currentFeed.attributionUrl,
                        onOpenUrl = { url -> openExternalUrl(context, url) }
                    )
                }
            }
        }
    }

    if (showSettings) {
        SettingsDialog(
            currentUrl = repository.getFeedUrl(),
            defaultUrl = repository.getDefaultFeedUrl(),
            onDismiss = { showSettings = false },
            onSave = { newUrl ->
                repository.setFeedUrl(newUrl)
                showSettings = false
                refresh(force = true)
            }
        )
    }
}

@Composable
private fun StatusLegendRow(nowLondon: ZonedDateTime) {
    val timeStr = remember(nowLondon.minute, nowLondon.hour) {
        DateTimeFormatter.ofPattern("HH:mm").format(nowLondon)
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(Color(0xFF18191E))
            .padding(horizontal = 16.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        Text(
            text = "Now $timeStr",
            color = AppChromeText,
            fontSize = 11.sp,
            fontWeight = FontWeight.SemiBold
        )
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            Box(
                modifier = Modifier
                    .size(7.dp)
                    .clip(CircleShape)
                    .background(StartedAccent)
            )
            Text("Started", color = StartedAccent, fontSize = 11.sp)
        }
        Text(
            text = "Finished",
            color = AppChromeMuted.copy(alpha = 0.7f),
            fontSize = 11.sp,
            textDecoration = TextDecoration.LineThrough
        )
        Text(
            text = "Sold out",
            color = SoldOutText,
            fontSize = 11.sp
        )
    }
}

@Composable
private fun DaySelectorRow(
    days: List<DaySchedule>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(AppChromeSurface)
            .horizontalScroll(rememberScrollState())
            .padding(horizontal = 12.dp, vertical = 10.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        days.forEachIndexed { idx, day ->
            val selected = idx == selectedIndex
            val bg = if (selected) Color(0xFFF4F2EE) else Color(0xFF282A31)
            val fg = if (selected) Color(0xFF141416) else Color(0xFFDCD9D2)
            val subFg = if (selected) Color(0xFF474540) else Color(0xFF9C9890)
            Column(
                modifier = Modifier
                    .clip(RoundedCornerShape(10.dp))
                    .background(bg)
                    .clickable { onSelect(idx) }
                    .padding(horizontal = 13.dp, vertical = 8.dp),
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                Text(
                    text = if (idx < 2) day.label else day.label.take(3),
                    color = fg,
                    fontSize = 13.sp,
                    fontWeight = if (selected) FontWeight.Bold else FontWeight.SemiBold
                )
                Text(
                    text = day.shortDate.replace(Regex("^[A-Za-z]+\\s+"), ""),
                    color = subFg,
                    fontSize = 11.sp
                )
            }
        }
    }
}

@Composable
private fun CinemaSection(
    dayDateIso: String,
    cinema: CinemaDay,
    nowLondon: ZonedDateTime,
    onOpenUrl: (String) -> Unit
) {
    val palette = CinemaPalettes.forCinema(cinema.id)

    val countBadgeText = remember(cinema.films, dayDateIso, nowLondon.minute, nowLondon.hour, nowLondon.dayOfMonth) {
        val total = cinema.films.size
        if (total == 0) {
            "0 films"
        } else {
            val stillShowingOrUpcoming = cinema.films.count { f ->
                f.showtimes.any { s ->
                    getScreeningState(dayDateIso, s.time, f.runtimeMins, nowLondon) != ScreeningState.FINISHED
                }
            }
            when {
                stillShowingOrUpcoming == total -> if (total == 1) "1 film" else "$total films"
                stillShowingOrUpcoming == 0 -> "All finished"
                else -> "$stillShowingOrUpcoming left"
            }
        }
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.background)
            .padding(horizontal = 16.dp, vertical = 20.dp)
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clickable(enabled = cinema.website.isNotBlank()) { onOpenUrl(cinema.website) },
            verticalAlignment = Alignment.CenterVertically
        ) {
            Box(
                modifier = Modifier
                    .width(5.dp)
                    .height(34.dp)
                    .clip(RoundedCornerShape(3.dp))
                    .background(palette.accent)
            )
            Spacer(modifier = Modifier.width(12.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = cinema.name,
                    color = palette.primaryText,
                    fontSize = 20.sp,
                    fontWeight = FontWeight.ExtraBold,
                    letterSpacing = (-0.2).sp
                )
                if (cinema.subtitle.isNotBlank()) {
                    Text(
                        text = cinema.subtitle,
                        color = palette.secondaryText,
                        fontSize = 12.sp
                    )
                }
            }
            Box(
                modifier = Modifier
                    .clip(RoundedCornerShape(20.dp))
                    .background(palette.pillBackground)
                    .padding(horizontal = 10.dp, vertical = 4.dp)
            ) {
                Text(
                    text = countBadgeText,
                    color = palette.accent,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.SemiBold
                )
            }
        }

        if (!cinema.error.isNullOrBlank() && cinema.status != "ok") {
            Spacer(modifier = Modifier.height(10.dp))
            Text(
                text = cinema.error,
                color = palette.secondaryText,
                fontSize = 12.sp,
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(8.dp))
                    .background(palette.surface)
                    .padding(horizontal = 12.dp, vertical = 8.dp)
            )
        }

        Spacer(modifier = Modifier.height(14.dp))

        if (cinema.films.isEmpty()) {
            Text(
                text = "No screenings listed for this day.",
                color = palette.secondaryText,
                fontSize = 14.sp,
                modifier = Modifier.padding(vertical = 8.dp)
            )
        } else {
            cinema.films.forEachIndexed { idx, film ->
                FilmRow(
                    dayDateIso = dayDateIso,
                    film = film,
                    palette = palette,
                    nowLondon = nowLondon,
                    onOpenUrl = onOpenUrl
                )
                if (idx < cinema.films.lastIndex) {
                    HorizontalDivider(
                        modifier = Modifier.padding(vertical = 12.dp),
                        thickness = 1.dp,
                        color = palette.divider
                    )
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun FilmRow(
    dayDateIso: String,
    film: FilmItem,
    palette: CinemaPalette,
    nowLondon: ZonedDateTime,
    onOpenUrl: (String) -> Unit
) {
    val states = remember(dayDateIso, film.showtimes, film.runtimeMins, nowLondon.minute, nowLondon.hour, nowLondon.dayOfMonth) {
        film.showtimes.map { getScreeningState(dayDateIso, it.time, film.runtimeMins, nowLondon) }
    }
    val allFinished = states.isNotEmpty() && states.all { it == ScreeningState.FINISHED }

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .alpha(if (allFinished) 0.58f else 1f)
            .clickable(enabled = film.url.isNotBlank()) { onOpenUrl(film.url) },
        verticalAlignment = Alignment.Top
    ) {
        PosterThumb(
            title = film.title,
            posterUrl = film.posterUrl,
            palette = palette
        )

        Spacer(modifier = Modifier.width(14.dp))

        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = film.title,
                color = palette.primaryText,
                fontSize = 16.sp,
                fontWeight = FontWeight.Bold,
                lineHeight = 20.sp
            )

            val metaParts = buildList {
                if (film.certificate.isNotBlank()) add(film.certificate)
                film.runtimeMins?.let { add("${it}m") }
                if (allFinished) add("All finished")
            }
            if (metaParts.isNotEmpty()) {
                Spacer(modifier = Modifier.height(2.dp))
                Text(
                    text = metaParts.joinToString(" · "),
                    color = palette.secondaryText,
                    fontSize = 12.sp
                )
            }

            Spacer(modifier = Modifier.height(10.dp))

            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                film.showtimes.forEachIndexed { idx, st ->
                    ShowtimePill(
                        showtime = st,
                        state = states[idx],
                        palette = palette,
                        onClick = {
                            val target = st.url.ifBlank { film.url }
                            if (target.isNotBlank()) onOpenUrl(target)
                        }
                    )
                }
            }
        }
    }
}

@Composable
private fun PosterThumb(
    title: String,
    posterUrl: String?,
    palette: CinemaPalette
) {
    val modifier = Modifier
        .width(74.dp)
        .aspectRatio(2f / 3f)
        .clip(RoundedCornerShape(6.dp))
        .background(palette.surface)
        .border(1.dp, palette.divider, RoundedCornerShape(6.dp))

    if (posterUrl.isNullOrBlank()) {
        PosterFallback(title = title, palette = palette, modifier = modifier)
    } else {
        SubcomposeAsyncImage(
            model = posterUrl,
            contentDescription = title,
            contentScale = ContentScale.Crop,
            modifier = modifier,
            loading = {
                Box(modifier = Modifier.fillMaxSize().background(palette.surface))
            },
            error = {
                PosterFallback(title = title, palette = palette, modifier = Modifier.fillMaxSize())
            }
        )
    }
}

@Composable
private fun PosterFallback(
    title: String,
    palette: CinemaPalette,
    modifier: Modifier
) {
    val initials = remember(title) {
        title.replace(Regex("^(?i)(the|a|an)\\s+"), "")
            .split(Regex("\\s+"))
            .filter { it.isNotBlank() }
            .take(2)
            .joinToString("") { it.first().uppercaseChar().toString() }
            .ifBlank { "•" }
    }
    Box(
        modifier = modifier.background(palette.pillBackground),
        contentAlignment = Alignment.Center
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            modifier = Modifier.padding(6.dp)
        ) {
            Text(
                text = initials,
                color = palette.accent,
                fontSize = 20.sp,
                fontWeight = FontWeight.ExtraBold
            )
            Spacer(modifier = Modifier.height(4.dp))
            Text(
                text = title,
                color = palette.secondaryText,
                fontSize = 9.sp,
                lineHeight = 11.sp,
                textAlign = TextAlign.Center,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}

@Composable
private fun ShowtimePill(
    showtime: ShowtimeItem,
    state: ScreeningState,
    palette: CinemaPalette,
    onClick: () -> Unit
) {
    val isSoldOut = showtime.soldOut
    val bgColor = when {
        state == ScreeningState.FINISHED -> palette.surface.copy(alpha = 0.55f)
        state == ScreeningState.STARTED -> StartedBg
        isSoldOut -> SoldOutBg
        else -> palette.pillBackground
    }
    val borderColor = when {
        state == ScreeningState.FINISHED -> palette.divider
        state == ScreeningState.STARTED -> StartedAccent.copy(alpha = 0.8f)
        isSoldOut -> SoldOutBorder.copy(alpha = 0.65f)
        else -> palette.accent.copy(alpha = 0.55f)
    }
    val timeColor = when {
        state == ScreeningState.FINISHED -> palette.secondaryText.copy(alpha = 0.72f)
        isSoldOut -> SoldOutText
        else -> palette.primaryText
    }
    val timeDecoration = if (state == ScreeningState.FINISHED) TextDecoration.LineThrough else TextDecoration.None

    val badgeText = when {
        state == ScreeningState.FINISHED -> "Finished"
        state == ScreeningState.STARTED && isSoldOut -> "Started · Sold out"
        state == ScreeningState.STARTED -> "Started"
        isSoldOut -> "Sold out"
        else -> ""
    }
    val badgeColor = when {
        state == ScreeningState.FINISHED -> palette.secondaryText.copy(alpha = 0.72f)
        state == ScreeningState.STARTED -> StartedAccent
        isSoldOut -> SoldOutText
        else -> palette.accent
    }

    Row(
        modifier = Modifier
            .clip(RoundedCornerShape(8.dp))
            .background(bgColor)
            .border(1.dp, borderColor, RoundedCornerShape(8.dp))
            .clickable { onClick() }
            .padding(horizontal = 10.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp)
    ) {
        if (state == ScreeningState.STARTED) {
            Box(
                modifier = Modifier
                    .size(6.dp)
                    .clip(CircleShape)
                    .background(StartedAccent)
            )
        }
        Text(
            text = showtime.time,
            color = timeColor,
            fontSize = 14.sp,
            fontWeight = FontWeight.SemiBold,
            textDecoration = timeDecoration
        )
        if (badgeText.isNotBlank()) {
            Text(
                text = badgeText,
                color = badgeColor,
                fontSize = 10.sp,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1
            )
        }
        if (state != ScreeningState.FINISHED && showtime.format.isNotBlank()) {
            Text(
                text = showtime.format,
                color = palette.accent,
                fontSize = 10.sp,
                fontWeight = FontWeight.Medium,
                maxLines = 1
            )
        }
    }
}

@Composable
private fun AttributionFooter(
    attribution: String,
    attributionUrl: String,
    onOpenUrl: (String) -> Unit
) {
    val label = attribution.ifBlank { "Screening data from Clusterflick (CC BY 4.0)" }
    val target = attributionUrl.ifBlank { "https://clusterflick.com" }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(AppChromeBg)
            .clickable { onOpenUrl(target) }
            .padding(horizontal = 16.dp, vertical = 18.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text(
            text = label,
            color = AppChromeMuted,
            fontSize = 11.sp,
            textAlign = TextAlign.Center
        )
        Spacer(modifier = Modifier.height(2.dp))
        Text(
            text = "Poster artwork from cinema websites",
            color = AppChromeMuted.copy(alpha = 0.65f),
            fontSize = 10.sp,
            textAlign = TextAlign.Center
        )
    }
}

@Composable
private fun EmptyState(
    isLoading: Boolean,
    status: String?,
    feedUrl: String,
    onRefresh: () -> Unit
) {
    Box(
        modifier = Modifier
            .fillMaxSize()
            .padding(28.dp),
        contentAlignment = Alignment.Center
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            if (isLoading) {
                CircularProgressIndicator(color = CinemaPalettes.Castle.accent)
                Spacer(modifier = Modifier.height(14.dp))
                Text("Loading cinema listings…", color = AppChromeText, fontSize = 15.sp)
            } else {
                Text(
                    text = if (status == "awaiting_first_scrape") {
                        "Waiting for first 5 AM scrape"
                    } else {
                        "No listings loaded yet"
                    },
                    color = AppChromeText,
                    fontSize = 18.sp,
                    fontWeight = FontWeight.Bold
                )
                Spacer(modifier = Modifier.height(8.dp))
                Text(
                    text = "Run the 'Daily Cinema Scrape' workflow on GitHub Actions, wait a couple of minutes for GitHub Pages to update, then tap Refresh below.",
                    color = AppChromeMuted,
                    fontSize = 14.sp,
                    textAlign = TextAlign.Center,
                    lineHeight = 20.sp
                )
                Spacer(modifier = Modifier.height(12.dp))
                Text(
                    text = feedUrl,
                    color = Color(0xFF7D7B75),
                    fontSize = 11.sp,
                    textAlign = TextAlign.Center
                )
                Spacer(modifier = Modifier.height(18.dp))
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(10.dp))
                        .background(CinemaPalettes.Castle.accent)
                        .clickable { onRefresh() }
                        .padding(horizontal = 20.dp, vertical = 10.dp)
                ) {
                    Text(
                        text = "Refresh now",
                        color = Color(0xFF1A1611),
                        fontWeight = FontWeight.Bold,
                        fontSize = 14.sp
                    )
                }
            }
        }
    }
}

@Composable
private fun SettingsDialog(
    currentUrl: String,
    defaultUrl: String,
    onDismiss: () -> Unit,
    onSave: (String) -> Unit
) {
    var draft by remember(currentUrl) { mutableStateOf(currentUrl) }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = AppChromeSurface,
        titleContentColor = AppChromeText,
        textContentColor = AppChromeMuted,
        title = { Text("Listings feed URL") },
        text = {
            Column {
                Text(
                    text = "Built automatically to point at your GitHub Pages feed. Only change this if you move your repository.",
                    fontSize = 13.sp,
                    lineHeight = 18.sp
                )
                Spacer(modifier = Modifier.height(12.dp))
                OutlinedTextField(
                    value = draft,
                    onValueChange = { draft = it },
                    singleLine = true,
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedTextColor = AppChromeText,
                        unfocusedTextColor = AppChromeText,
                        focusedBorderColor = CinemaPalettes.Castle.accent,
                        unfocusedBorderColor = Color(0xFF474952)
                    )
                )
                if (draft != defaultUrl) {
                    TextButton(onClick = { draft = defaultUrl }) {
                        Text("Reset to default", color = CinemaPalettes.Castle.accent)
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { onSave(draft) }) {
                Text("Save", color = CinemaPalettes.Castle.accent, fontWeight = FontWeight.Bold)
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("Cancel", color = AppChromeMuted)
            }
        }
    )
}

private fun formatUpdatedLabel(isoString: String?): Pair<String, Boolean> {
    if (isoString.isNullOrBlank()) return "Not scraped yet" to false
    return try {
        val instant = Instant.parse(isoString)
        val local = instant.atZone(LONDON_ZONE)
        val fmt = DateTimeFormatter.ofPattern("EEE d MMM, HH:mm")
        val ageHours = Duration.between(instant, Instant.now()).toHours()
        val stale = ageHours >= 26
        val prefix = if (stale) "Last updated (stale): " else "Updated "
        (prefix + fmt.format(local)) to stale
    } catch (_: Exception) {
        "Updated $isoString" to false
    }
}

private fun openExternalUrl(context: Context, url: String) {
    try {
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        context.startActivity(intent)
    } catch (_: ActivityNotFoundException) {
        Toast.makeText(context, "No browser available to open link.", Toast.LENGTH_SHORT).show()
    }
}
