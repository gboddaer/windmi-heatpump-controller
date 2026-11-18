package com.windmi.controller

/** What a back press should do. */
enum class BackAction { GoBack, AskLeave }

/**
 * The back button rule, kept separate from the Activity so it can be tested
 * without a device: history first, and only at the first page a way out.
 */
object NavigationPolicy {
    fun backAction(canGoBack: Boolean): BackAction =
        if (canGoBack) BackAction.GoBack else BackAction.AskLeave
}
