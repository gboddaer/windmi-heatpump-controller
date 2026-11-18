package com.windmi.controller

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * The address is typed on a phone keyboard: bare hosts, stray slashes and the
 * occasional wrong scheme all happen. Whatever survives normalisation must be a
 * URL the WebView can load, or the user gets a blank screen with no clue.
 */
class AddressTest {

    @Test
    fun `blank input falls back to the default controller address`() {
        assertEquals(Address.DEFAULT, Address.normalize(null))
        assertEquals(Address.DEFAULT, Address.normalize(""))
        assertEquals(Address.DEFAULT, Address.normalize("   "))
    }

    @Test
    fun `bare host gets http and the controller port`() {
        assertEquals("http://192.168.123.150:8080", Address.normalize("192.168.123.150"))
    }

    @Test
    fun `explicit port is kept`() {
        assertEquals("http://192.168.123.150:9090", Address.normalize("192.168.123.150:9090"))
    }

    @Test
    fun `https and its port are preserved`() {
        assertEquals("https://controller.lan:8443", Address.normalize("https://controller.lan:8443"))
    }

    @Test
    fun `trailing slash and surrounding spaces are removed`() {
        assertEquals("http://controller.lan:8080", Address.normalize("http://controller.lan/"))
        assertEquals("http://controller.lan:8080", Address.normalize("  controller.lan  "))
    }

    @Test
    fun `unsupported or impossible input is rejected instead of guessed`() {
        assertNull(Address.normalize("ftp://controller.lan"))
        assertNull(Address.normalize("two words"))
        assertNull(Address.normalize("::"))
        assertNull(Address.normalize("http://"))
    }
}
