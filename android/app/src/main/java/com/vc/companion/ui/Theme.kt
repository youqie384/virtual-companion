package com.vc.companion.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val DarkColors = darkColorScheme(
    primary = Color(0xFFE8B4A0),
    onPrimary = Color(0xFF2A1710),
    secondary = Color(0xFF9DB4C0),
    background = Color(0xFF0F1115),
    surface = Color(0xFF171A20),
    surfaceVariant = Color(0xFF20242C),
    onBackground = Color(0xFFEDE8E3),
    onSurface = Color(0xFFEDE8E3),
    onSurfaceVariant = Color(0xFFB7AFAA),
)

private val LightColors = lightColorScheme(
    primary = Color(0xFF8C4A32),
    secondary = Color(0xFF3D5A66),
    background = Color(0xFFFAF7F4),
    surface = Color(0xFFFFFFFF),
)

@Composable
fun VirtualCompanionTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    MaterialTheme(
        colorScheme = if (darkTheme) DarkColors else LightColors,
        content = content,
    )
}
