package com.hackneycinema.app.ui

import androidx.compose.ui.graphics.Color

data class CinemaPalette(
    val background: Color,
    val surface: Color,
    val pillBackground: Color,
    val accent: Color,
    val primaryText: Color,
    val secondaryText: Color,
    val divider: Color
)

/**
 * Background colours tuned from each cinema's logo identity.
 * Feel free to tweak any hex value below and push to GitHub to rebuild the APK.
 */
object CinemaPalettes {
    val Castle = CinemaPalette(
        background = Color(0xFF1E1A15),     // Deep warm charcoal
        surface = Color(0xFF29231C),
        pillBackground = Color(0xFF332B21),
        accent = Color(0xFFE5BE62),         // Marquee gold
        primaryText = Color(0xFFF7F2E7),
        secondaryText = Color(0xFFC8BCA6),
        divider = Color(0xFF3B3227)
    )

    val Picturehouse = CinemaPalette(
        background = Color(0xFF3A1428),     // Deep plum / burgundy
        surface = Color(0xFF471B32),
        pillBackground = Color(0xFF56213D),
        accent = Color(0xFFF4789C),         // Picturehouse rose/magenta
        primaryText = Color(0xFFFAF2F5),
        secondaryText = Color(0xFFD8B8C6),
        divider = Color(0xFF5E2543)
    )

    val Rio = CinemaPalette(
        background = Color(0xFF0D3B3E),     // Art Deco teal
        surface = Color(0xFF13484C),
        pillBackground = Color(0xFF1A595E),
        accent = Color(0xFFF48C72),         // Art Deco coral
        primaryText = Color(0xFFF1F8F7),
        secondaryText = Color(0xFFB1CDCB),
        divider = Color(0xFF1E6469)
    )

    val Vue = CinemaPalette(
        background = Color(0xFF10203B),     // Vue midnight navy
        surface = Color(0xFF162B4E),
        pillBackground = Color(0xFF1F3863),
        accent = Color(0xFFF57C20),         // Vue orange
        primaryText = Color(0xFFF3F6FB),
        secondaryText = Color(0xFFB2C0D6),
        divider = Color(0xFF244070)
    )

    val Fallback = CinemaPalette(
        background = Color(0xFF1C1D22),
        surface = Color(0xFF262830),
        pillBackground = Color(0xFF31343E),
        accent = Color(0xFF8ECAE6),
        primaryText = Color(0xFFF4F4F6),
        secondaryText = Color(0xFFB8BCC6),
        divider = Color(0xFF363945)
    )

    fun forCinema(id: String): CinemaPalette = when (id.lowercase()) {
        "castle" -> Castle
        "picturehouse" -> Picturehouse
        "rio" -> Rio
        "vue" -> Vue
        else -> Fallback
    }
}

val AppChromeBg = Color(0xFF121214)
val AppChromeSurface = Color(0xFF1C1D22)
val AppChromeText = Color(0xFFF4F2EE)
val AppChromeMuted = Color(0xFFABA79F)
val StaleAmber = Color(0xFFF2B84B)
