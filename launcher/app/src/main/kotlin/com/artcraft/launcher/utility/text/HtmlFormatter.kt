package com.artcraft.launcher.utility.text

import android.text.SpannableStringBuilder
import android.text.style.BulletSpan
import android.text.style.ClickableSpan
import android.text.style.URLSpan
import android.text.util.Linkify
import android.view.View
import androidx.core.text.util.LinkifyCompat
import com.artcraft.launcher.data.model.Html

/**
 * Formats an HTML string into a styled [SpannableStringBuilder].
 *
 * Behaviors:
 * - Parses HTML with HtmlCompat.FROM_HTML_MODE_LEGACY
 * - Trims leading/trailing excessive newlines and collapses sequences of 3+ newlines into 2
 * - Linkifies web and email addresses
 * - Optionally replaces URLSpan with a [ClickableSpan] that invokes [onUrlClick]
 * - Replaces BulletSpan occurrences with a plain "• " bullet character
 */
fun Html.format(
    onUrlClick: ((String) -> Unit)? = null, // FIXME: Remove once legacy is removed
): SpannableStringBuilder {
    val builder = run {
        val raw = if (isPlainText) {
            SpannableStringBuilder(toString())
        } else {
            SpannableStringBuilder(toSpanned())
        }
        val last = raw.indexOfLast { it != '\n' }
        val first = raw.indexOfFirst { it != '\n' }
        if (last >= 0) {
            raw.delete(last + 1, raw.length)
        }
        if (first in 1 until last) {
            raw.delete(0, first - 1)
        }
        generateSequence(raw) {
            val index = it.indexOf("\n\n\n")
            if (index >= 0) it.delete(index, index + 1) else null
        }.last()
    }

    LinkifyCompat.addLinks(builder, Linkify.WEB_URLS or Linkify.EMAIL_ADDRESSES)

    if (onUrlClick != null) {
        val urlSpans = builder.getSpans(0, builder.length, URLSpan::class.java).orEmpty()
        for (span in urlSpans) {
            val start = builder.getSpanStart(span)
            val end = builder.getSpanEnd(span)
            val flags = builder.getSpanFlags(span)
            val url = span.url
            builder.removeSpan(span)
            builder.setSpan(
                object : ClickableSpan() {
                    override fun onClick(widget: View) {
                        onUrlClick.invoke(url)
                    }
                },
                start,
                end,
                flags,
            )
        }
    }

    val bulletSpans = builder
        .getSpans(0, builder.length, BulletSpan::class.java)
        .orEmpty()
        .asSequence()
        .map { it to builder.getSpanStart(it) }
        .sortedByDescending { it.second }
    for ((span, start) in bulletSpans) {
        builder.removeSpan(span)
        builder.insert(start, "\u2022 ")
    }
    return builder
}

fun formatHtml(
    html: String,
    onUrlClick: ((String) -> Unit)?,
): SpannableStringBuilder = formatRichText(html, onUrlClick)

/**
 * Renders Markdown and/or HTML (used in app About descriptions and Release changelogs)
 * into a styled [SpannableStringBuilder] without requiring external Markdown dependencies.
 */
fun formatRichText(
    input: String,
    onUrlClick: ((String) -> Unit)? = null,
): SpannableStringBuilder {
    val trimmed = input.trim()
    if (trimmed.isEmpty()) return SpannableStringBuilder()
    val htmlString = if (looksLikeHtmlDocument(trimmed)) {
        trimmed
    } else {
        markdownToHtml(trimmed)
    }
    return Html(htmlString).format(onUrlClick)
}

private val HTML_BLOCK_TAG_REGEX = Regex(
    "</?(?:p|div|ul|ol|li|h[1-6]|br|table|tr|td|th|pre|blockquote)\\b[^>]*>",
    RegexOption.IGNORE_CASE,
)

private fun looksLikeHtmlDocument(text: String): Boolean {
    // Only bypass Markdown conversion when actual block-level HTML tags are present
    // AND there are no obvious Markdown headings/lists/bold markers.
    val hasHtmlBlocks = HTML_BLOCK_TAG_REGEX.containsMatchIn(text)
    if (!hasHtmlBlocks) return false
    val hasMarkdownMarkers = MARKDOWN_DETECT_REGEX.containsMatchIn(text)
    return !hasMarkdownMarkers
}

private val MARKDOWN_DETECT_REGEX = Regex(
    "(?m)(^#{1,6}\\s+|^\\s*[-*+]\\s+|^\\s*```|\\*\\*[^*]+\\*\\*|\\[[^\\]]+\\]\\(https?://[^)]+\\))",
)

private val HEADING_REGEX = Regex("^(#{1,6})\\s+(.*?)(?:\\s+#+)?$")
private val UNORDERED_LIST_REGEX = Regex("^(\\s*)[-*+]\\s+(.*)$")
private val ORDERED_LIST_REGEX = Regex("^(\\s*)(\\d+)\\.\\s+(.*)$")
private val BLOCKQUOTE_REGEX = Regex("^>\\s?(.*)$")
private val HR_REGEX = Regex("^\\s*(?:---+|\\*{3,}|___+)\\s*$")
private val INLINE_CODE_REGEX = Regex("`([^`]+)`")
private val IMAGE_REGEX = Regex("!\\[([^\\]]*)\\]\\([^)]+\\)")
private val LINK_REGEX = Regex("\\[([^\\]]+)\\]\\((https?://[^)\\s]+)\\)")
private val BOLD_ITALIC_REGEX = Regex("\\*\\*\\*(.+?)\\*\\*\\*")
private val BOLD_REGEX = Regex("\\*\\*(.+?)\\*\\*|__(.+?)__")
private val ITALIC_REGEX = Regex("(?<![\\w*])\\*([^*\\n]+)\\*(?![\\w*])")
private val STRIKE_REGEX = Regex("~~(.+?)~~")

private fun escapeHtml(text: String): String = text
    .replace("&", "&amp;")
    .replace("<", "&lt;")
    .replace(">", "&gt;")

private fun markdownToHtml(markdown: String): String {
    val lines = markdown.replace("\r\n", "\n").replace('\r', '\n').split('\n')
    val out = StringBuilder()
    var inCodeBlock = false
    val codeBuffer = StringBuilder()
    var prevWasBlank = true

    fun appendBreakIfNeeded(doubleBreak: Boolean) {
        if (out.isEmpty()) return
        if (doubleBreak) {
            if (!out.endsWith("<br><br>") && !out.endsWith("</pre>")) {
                if (out.endsWith("<br>")) out.append("<br>") else out.append("<br><br>")
            }
        } else {
            if (!out.endsWith("<br>") && !out.endsWith("</pre>") && !out.endsWith("</b>")) {
                out.append("<br>")
            } else if (out.endsWith("</b>")) {
                out.append("<br>")
            }
        }
    }

    for (rawLine in lines) {
        val trimmedLine = rawLine.trimEnd()
        if (trimmedLine.trimStart().startsWith("```")) {
            if (inCodeBlock) {
                if (out.isNotEmpty()) out.append("<br>")
                out.append("<tt>")
                out.append(escapeHtml(codeBuffer.toString().trimEnd('\n')).replace("\n", "<br>"))
                out.append("</tt>")
                codeBuffer.setLength(0)
                inCodeBlock = false
                prevWasBlank = false
            } else {
                inCodeBlock = true
            }
            continue
        }

        if (inCodeBlock) {
            codeBuffer.append(rawLine).append('\n')
            continue
        }

        if (trimmedLine.isBlank()) {
            prevWasBlank = true
            continue
        }

        if (HR_REGEX.matches(trimmedLine)) {
            appendBreakIfNeeded(doubleBreak = true)
            prevWasBlank = true
            continue
        }

        val headingMatch = HEADING_REGEX.matchEntire(trimmedLine.trimStart())
        if (headingMatch != null) {
            if (out.isNotEmpty()) appendBreakIfNeeded(doubleBreak = true)
            val content = formatInlineMarkdown(headingMatch.groupValues[2].trim())
            out.append("<b>").append(content).append("</b>")
            prevWasBlank = false
            continue
        }

        val ulMatch = UNORDERED_LIST_REGEX.matchEntire(trimmedLine)
        if (ulMatch != null) {
            val indentSpaces = ulMatch.groupValues[1].length
            val prefix = if (indentSpaces >= 2) "&nbsp;&nbsp;&nbsp;&#9702; " else "&bull; "
            if (out.isNotEmpty()) {
                out.append(if (prevWasBlank && !out.endsWith("<br><br>")) "<br><br>" else "<br>")
            }
            out.append(prefix).append(formatInlineMarkdown(ulMatch.groupValues[2].trim()))
            prevWasBlank = false
            continue
        }

        val olMatch = ORDERED_LIST_REGEX.matchEntire(trimmedLine)
        if (olMatch != null) {
            val indentSpaces = olMatch.groupValues[1].length
            val prefix = if (indentSpaces >= 2) "&nbsp;&nbsp;&nbsp;" else ""
            if (out.isNotEmpty()) {
                out.append(if (prevWasBlank && !out.endsWith("<br><br>")) "<br><br>" else "<br>")
            }
            out.append(prefix)
                .append(olMatch.groupValues[2])
                .append(". ")
                .append(formatInlineMarkdown(olMatch.groupValues[3].trim()))
            prevWasBlank = false
            continue
        }

        val quoteMatch = BLOCKQUOTE_REGEX.matchEntire(trimmedLine.trimStart())
        if (quoteMatch != null) {
            if (out.isNotEmpty()) {
                out.append(if (prevWasBlank) "<br><br>" else "<br>")
            }
            out.append("&nbsp;&#9474;&nbsp;<i>")
                .append(formatInlineMarkdown(quoteMatch.groupValues[1].trim()))
                .append("</i>")
            prevWasBlank = false
            continue
        }

        if (out.isNotEmpty()) {
            out.append(if (prevWasBlank) "<br><br>" else "<br>")
        }
        out.append(formatInlineMarkdown(trimmedLine))
        prevWasBlank = false
    }

    if (inCodeBlock && codeBuffer.isNotEmpty()) {
        if (out.isNotEmpty()) out.append("<br>")
        out.append("<tt>")
        out.append(escapeHtml(codeBuffer.toString().trimEnd('\n')).replace("\n", "<br>"))
        out.append("</tt>")
    }

    return out.toString()
}

private fun formatInlineMarkdown(raw: String): String {
    // Protect inline code spans first so markers inside backticks aren't rewritten.
    val codePlaceholders = mutableListOf<String>()
    var text = INLINE_CODE_REGEX.replace(raw) { m ->
        val idx = codePlaceholders.size
        codePlaceholders.add("<tt>${escapeHtml(m.groupValues[1])}</tt>")
        "\u0000CODE$idx\u0000"
    }

    // Protect Markdown links before escaping/italic rules.
    val linkPlaceholders = mutableListOf<String>()
    text = IMAGE_REGEX.replace(text) { m ->
        m.groupValues[1].trim()
    }
    text = LINK_REGEX.replace(text) { m ->
        val idx = linkPlaceholders.size
        val label = escapeHtml(m.groupValues[1])
        val url = m.groupValues[2]
        linkPlaceholders.add("<a href=\"$url\">$label</a>")
        "\u0000LINK$idx\u0000"
    }

    // Escape remaining raw HTML characters unless line already looks like simple safe anchor tags.
    if (!text.contains("<a ", ignoreCase = true) && !text.contains("<br", ignoreCase = true)) {
        text = escapeHtml(text)
    }

    text = BOLD_ITALIC_REGEX.replace(text) { "<b><i>${it.groupValues[1]}</i></b>" }
    text = BOLD_REGEX.replace(text) {
        val inner = it.groupValues[1].ifEmpty { it.groupValues[2] }
        "<b>$inner</b>"
    }
    text = ITALIC_REGEX.replace(text) { "<i>${it.groupValues[1]}</i>" }
    text = STRIKE_REGEX.replace(text) { "<s>${it.groupValues[1]}</s>" }

    linkPlaceholders.forEachIndexed { idx, html ->
        text = text.replace("\u0000LINK$idx\u0000", html)
    }
    codePlaceholders.forEachIndexed { idx, html ->
        text = text.replace("\u0000CODE$idx\u0000", html)
    }
    return text
}
