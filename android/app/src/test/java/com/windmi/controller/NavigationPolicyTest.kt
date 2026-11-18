package com.windmi.controller

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Back must never strand the owner: inside the app it walks page history, and
 * only on the first page does it offer a way out.
 */
class NavigationPolicyTest {

    @Test
    fun `back walks the page history when there is history`() {
        assertEquals(BackAction.GoBack, NavigationPolicy.backAction(canGoBack = true))
    }

    @Test
    fun `back at the first page offers to leave`() {
        assertEquals(BackAction.AskLeave, NavigationPolicy.backAction(canGoBack = false))
    }
}
