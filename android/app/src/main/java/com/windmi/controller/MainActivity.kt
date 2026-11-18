package com.windmi.controller

import android.app.Activity
import android.os.Bundle
import android.widget.FrameLayout

/** Placeholder so the project has something to build; the real screen arrives in Task 4. */
class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(FrameLayout(this))
    }
}
