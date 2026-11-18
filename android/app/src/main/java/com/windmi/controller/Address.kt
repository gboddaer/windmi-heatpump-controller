package com.windmi.controller

import java.net.URI

/**
 * The controller address as typed by the owner.
 *
 * A phone keyboard produces bare hosts and stray slashes far more often than a
 * canonical URL, so anything that can be understood is repaired and anything
 * that cannot is refused rather than guessed: a guessed URL means a blank page
 * with no explanation.
 */
object Address {

    /** Where the controller answers on the LAN when nothing else was chosen. */
    const val DEFAULT = "http://192.168.123.150:8080"

    /** SharedPreferences key for the stored address. */
    const val STORED_KEY = "base_url"

    private const val DEFAULT_PORT = 8080

    /**
     * @return a loadable `scheme://host:port` URL, [DEFAULT] for blank input,
     *         or null when the text cannot be a controller address.
     */
    fun normalize(input: String?): String? {
        val raw = input?.trim().orEmpty()
        if (raw.isEmpty()) {
            return DEFAULT
        }
        if (raw.any { it.isWhitespace() }) {
            return null
        }

        val withScheme = if (raw.contains("://")) raw else "http://$raw"
        val uri = try {
            URI(withScheme)
        } catch (invalid: Exception) {
            return null
        }

        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") {
            return null
        }
        val host = uri.host?.takeIf { it.isNotBlank() } ?: return null
        val port = if (uri.port == -1) DEFAULT_PORT else uri.port
        if (port !in 1..65535) {
            return null
        }
        return "$scheme://$host:$port"
    }
}
