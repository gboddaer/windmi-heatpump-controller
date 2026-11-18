package com.windmi.controller

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView

/**
 * The controller UI, full screen.
 *
 * Nothing is bundled: the page is fetched from the controller every launch, so a
 * UI deploy on the server shows up here without touching the app. The app only
 * owns what a browser tab cannot give: no browser chrome, and a way to change the
 * controller address on the phone itself.
 */
class MainActivity : Activity() {

    private lateinit var webView: WebView
    private lateinit var errorPanel: LinearLayout
    private lateinit var errorText: TextView

    private val preferences by lazy { getSharedPreferences("windmi", Context.MODE_PRIVATE) }

    private var baseUrl: String = Address.DEFAULT

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        baseUrl = Address.normalize(preferences.getString(Address.STORED_KEY, null)) ?: Address.DEFAULT

        val root = FrameLayout(this)
        webView = buildWebView()
        root.addView(
            webView,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )
        errorPanel = buildErrorPanel()
        root.addView(
            errorPanel,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )
        setContentView(root)

        hideSystemBars()
        loadController()
    }

    private fun buildWebView(): WebView = WebView(this).apply {
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.setSupportZoom(false)
        setBackgroundColor(Color.WHITE)
        webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView?, url: String?) {
                errorPanel.visibility = View.GONE
            }

            override fun onReceivedError(
                view: WebView?,
                request: WebResourceRequest?,
                error: WebResourceError?
            ) {
                // Only a failed top-level page is worth a screen of its own; a
                // missing sub-resource must not replace a mostly working page.
                if (request?.isForMainFrame == true) {
                    showError(error?.description?.toString())
                }
            }
        }
    }

    private fun buildErrorPanel(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = android.view.Gravity.CENTER
        setBackgroundColor(Color.parseColor("#0F1720"))
        setPadding(48, 48, 48, 48)
        visibility = View.GONE

        addView(TextView(this@MainActivity).apply {
            text = getString(R.string.unreachable_title)
            setTextColor(Color.WHITE)
            textSize = 20f
        })

        errorText = TextView(this@MainActivity).apply {
            setTextColor(Color.parseColor("#9AA4B2"))
            textSize = 14f
            setPadding(0, 16, 0, 32)
        }
        addView(errorText)

        addView(Button(this@MainActivity).apply {
            text = getString(R.string.retry)
            setOnClickListener { loadController() }
        })

        addView(Button(this@MainActivity).apply {
            text = getString(R.string.change_address)
            setOnClickListener { showAddressDialog() }
        })
    }

    private fun loadController() {
        errorPanel.visibility = View.GONE
        webView.loadUrl(baseUrl)
    }

    private fun showError(detail: String?) {
        errorText.text = buildString {
            append(baseUrl)
            append('\n')
            append(getString(R.string.unreachable_hint))
            if (!detail.isNullOrBlank()) {
                append('\n')
                append(detail)
            }
        }
        errorPanel.visibility = View.VISIBLE
    }

    private fun showAddressDialog() {
        val input = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setText(baseUrl)
            setSelection(text.length)
        }

        AlertDialog.Builder(this)
            .setTitle(R.string.controller_address)
            .setView(input)
            .setPositiveButton(R.string.save) { _, _ ->
                val normalized = Address.normalize(input.text.toString())
                if (normalized == null) {
                    AlertDialog.Builder(this)
                        .setMessage(R.string.invalid_address)
                        .setPositiveButton(android.R.string.ok, null)
                        .show()
                    return@setPositiveButton
                }
                baseUrl = normalized
                preferences.edit().putString(Address.STORED_KEY, normalized).apply()
                loadController()
            }
            .setNegativeButton(android.R.string.cancel, null)
            .show()
    }

    private fun askToLeave() {
        AlertDialog.Builder(this)
            .setMessage(R.string.leave_question)
            .setPositiveButton(R.string.leave) { _, _ -> finish() }
            .setNeutralButton(R.string.settings) { _, _ -> showAddressDialog() }
            .setNegativeButton(android.R.string.cancel, null)
            .show()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        when (NavigationPolicy.backAction(webView.canGoBack())) {
            BackAction.GoBack -> webView.goBack()
            BackAction.AskLeave -> askToLeave()
        }
    }

    override fun onResume() {
        super.onResume()
        // A page that slept with the screen may be hours stale; cheap to reload.
        webView.reload()
    }

    private fun hideSystemBars() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.let {
                it.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                // Never locked: a swipe always brings the bars back.
                it.systemBarsBehavior =
                    WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (View.SYSTEM_UI_FLAG_FULLSCREEN
                or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY)
        }
    }
}
