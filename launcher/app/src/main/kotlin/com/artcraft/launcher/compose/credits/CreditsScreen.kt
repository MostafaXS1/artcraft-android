package com.artcraft.launcher.compose.credits

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.artcraft.launcher.R
import com.artcraft.launcher.compose.components.BackButton
import androidx.compose.ui.res.stringResource

private const val UPSTREAM_URL = "https://github.com/Droid-ify/client"
private const val ARTCRAFT_URL = "https://github.com/MostafaXS1/artcraft-android"
private const val GPL_URL = "https://www.gnu.org/licenses/gpl-3.0.html"

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CreditsScreen(onBackClick: () -> Unit) {
    val context = LocalContext.current
    val uriHandler = LocalUriHandler.current
    val appCredits = remember {
        context.assets.open("credits_apps.txt").bufferedReader().use { it.readLines() }
    }
    val gplText = remember {
        context.assets.open("GPL-3.0.txt").bufferedReader().use { it.readText() }
    }

    Scaffold(
        modifier = Modifier.fillMaxSize(),
        topBar = {
            TopAppBar(
                modifier = Modifier.fillMaxWidth(),
                title = { Text(text = stringResource(R.string.credits_and_licenses)) },
                navigationIcon = { BackButton(onBackClick) },
            )
        },
    ) { contentPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(contentPadding)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 12.dp),
        ) {
            Text(
                text = "Android-Anything",
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.SemiBold,
            )
            Spacer(Modifier.height(8.dp))
            Text(
                text = "A modified fork of Droid-ify, the upstream open-source F-Droid client base, licensed under the GNU General Public License v3.0 or later (GPL-3.0-or-later).",
                style = MaterialTheme.typography.bodyMedium,
            )
            Spacer(Modifier.height(4.dp))
            TextButton(onClick = { uriHandler.openUri(UPSTREAM_URL) }) {
                Text(
                    text = "Droid-ify upstream source (GPL-3.0-or-later)",
                    fontFamily = FontFamily.Monospace,
                )
            }
            TextButton(onClick = { uriHandler.openUri(ARTCRAFT_URL) }) {
                Text(
                    text = ARTCRAFT_URL,
                    fontFamily = FontFamily.Monospace,
                )
            }
            TextButton(onClick = { uriHandler.openUri(GPL_URL) }) {
                Text(
                    text = "GNU GPL v3 license",
                    fontFamily = FontFamily.Monospace,
                )
            }
            Text(
                text = "Typefaces: Archivo and Geist Mono (SIL Open Font License 1.1)",
                style = MaterialTheme.typography.bodySmall,
                fontFamily = FontFamily.Monospace,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 4.dp),
            )

            Spacer(Modifier.height(18.dp))
            Text(
                text = "Android-Anything apps",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
            )
            Spacer(Modifier.height(4.dp))
            Text(
                text = "The official Storytold suite apps and community ports remain the work of their respective authors and contributors. Each app is built from its own upstream repository.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(8.dp))
            SelectionContainer {
                Column {
                    appCredits.forEach { line ->
                        Text(
                            text = line,
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(vertical = 4.dp),
                        )
                    }
                }
            }

            Spacer(Modifier.height(20.dp))
            Text(
                text = "GNU General Public License v3.0",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
            )
            Spacer(Modifier.height(8.dp))
            SelectionContainer {
                Text(
                    text = gplText,
                    style = MaterialTheme.typography.bodySmall,
                    fontFamily = FontFamily.Monospace,
                )
            }
            Spacer(Modifier.height(24.dp))
        }
    }
}
