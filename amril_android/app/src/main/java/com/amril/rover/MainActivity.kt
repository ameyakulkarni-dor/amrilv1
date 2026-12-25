package com.amril.rover

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Bundle
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.provider.Settings
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsControllerCompat

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private var connectivityManager: ConnectivityManager? = null
    private var wifiNetworkCallback: ConnectivityManager.NetworkCallback? = null
    @Volatile
    private var boundWifiNetwork: Network? = null
    private var lastBackPressMs: Long = 0L

    companion object {
        private const val MOBILE_UI_URL = "file:///android_asset/mobile_ui/index.html"
        private const val DARK_BG_COLOR = "#0B1120"
        private const val BACK_EXIT_WINDOW_MS = 2000L
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        configureSystemBars()
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        connectivityManager = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
        bindToRobotWifi()

        webView = WebView(this).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
            setBackgroundColor(Color.parseColor(DARK_BG_COLOR))
            overScrollMode = View.OVER_SCROLL_NEVER
            isHorizontalScrollBarEnabled = false
            isVerticalScrollBarEnabled = false
        }

        configureWebView(webView)
        setContentView(webView)

        setupBackNavigation()
        webView.loadUrl(MOBILE_UI_URL)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        // Re-ensure Wi-Fi process binding when resumed via amril://open deep link
        if (wifiNetworkCallback == null) {
            bindToRobotWifi()
        }
    }

    private fun configureSystemBars() {
        WindowCompat.setDecorFitsSystemWindows(window, true)
        val darkColor = Color.parseColor(DARK_BG_COLOR)
        window.statusBarColor = darkColor
        window.navigationBarColor = darkColor
        val insetsController = WindowInsetsControllerCompat(window, window.decorView)
        insetsController.isAppearanceLightStatusBars = false
        insetsController.isAppearanceLightNavigationBars = false
    }

    @SuppressLint("SetJavaScriptEnabled")
    @Suppress("DEPRECATION")
    private fun configureWebView(view: WebView) {
        val settings = view.settings
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.allowFileAccess = true
        settings.allowFileAccessFromFileURLs = true
        settings.allowUniversalAccessFromFileURLs = true
        settings.mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
        settings.cacheMode = WebSettings.LOAD_NO_CACHE
        settings.mediaPlaybackRequiresUserGesture = false
        settings.setSupportZoom(false)
        settings.builtInZoomControls = false
        settings.displayZoomControls = false
        settings.useWideViewPort = true
        settings.loadWithOverviewMode = true

        view.addJavascriptInterface(AndroidBridge(), "AndroidBridge")
        view.webChromeClient = WebChromeClient()
        view.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(
                view: WebView?,
                request: WebResourceRequest?
            ): Boolean {
                val uri = request?.url ?: return false
                return when (uri.scheme?.lowercase()) {
                    "file", "http", "https" -> false
                    "amril" -> true
                    else -> {
                        try {
                            startActivity(Intent(Intent.ACTION_VIEW, uri))
                        } catch (_: Exception) {
                            // Ignore unresolvable external URI schemes
                        }
                        true
                    }
                }
            }
        }
    }

    /**
     * Requests a Wi-Fi network without requiring NET_CAPABILITY_INTERNET and binds
     * this app process to it. This ensures HTTP traffic to 10.42.0.1:8080 routes over
     * the standalone AMRIL-Bot AP even when cellular 4G/5G mobile data is enabled.
     */
    private fun bindToRobotWifi() {
        val cm = connectivityManager ?: return
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .build()

        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                super.onAvailable(network)
                boundWifiNetwork = network
                try {
                    cm.bindProcessToNetwork(network)
                } catch (_: Exception) {
                    // Best-effort process binding
                }
            }

            override fun onLost(network: Network) {
                super.onLost(network)
                if (boundWifiNetwork == network) {
                    boundWifiNetwork = null
                    try {
                        cm.bindProcessToNetwork(null)
                    } catch (_: Exception) {
                        // Ignore unbind errors
                    }
                }
            }

            override fun onUnavailable() {
                super.onUnavailable()
                boundWifiNetwork = null
                try {
                    cm.bindProcessToNetwork(null)
                } catch (_: Exception) {
                    // Ignore unbind errors
                }
            }
        }

        wifiNetworkCallback = callback
        try {
            cm.requestNetwork(request, callback)
        } catch (_: SecurityException) {
            wifiNetworkCallback = null
        } catch (_: Exception) {
            wifiNetworkCallback = null
        }
    }

    private fun unbindFromRobotWifi() {
        val cm = connectivityManager
        val callback = wifiNetworkCallback
        wifiNetworkCallback = null
        boundWifiNetwork = null

        if (cm != null) {
            try {
                cm.bindProcessToNetwork(null)
            } catch (_: Exception) {
                // Ignore unbind errors
            }
            if (callback != null) {
                try {
                    cm.unregisterNetworkCallback(callback)
                } catch (_: Exception) {
                    // Already unregistered
                }
            }
        }
    }

    private fun setupBackNavigation() {
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (::webView.isInitialized && webView.canGoBack()) {
                    webView.goBack()
                    return
                }
                val now = System.currentTimeMillis()
                if (now - lastBackPressMs <= BACK_EXIT_WINDOW_MS) {
                    finish()
                } else {
                    lastBackPressMs = now
                    Toast.makeText(
                        this@MainActivity,
                        getString(R.string.press_back_again),
                        Toast.LENGTH_SHORT
                    ).show()
                }
            }
        })
    }

    override fun onDestroy() {
        unbindFromRobotWifi()
        if (::webView.isInitialized) {
            webView.removeJavascriptInterface("AndroidBridge")
            webView.stopLoading()
            webView.destroy()
        }
        super.onDestroy()
    }

    inner class AndroidBridge {

        @JavascriptInterface
        fun vibrate(ms: Long) {
            val duration = ms.coerceIn(1L, 1000L)
            try {
                val vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    val manager = getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                    manager?.defaultVibrator
                } else {
                    @Suppress("DEPRECATION")
                    getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
                }
                if (vibrator?.hasVibrator() == true) {
                    vibrator.vibrate(
                        VibrationEffect.createOneShot(duration, VibrationEffect.DEFAULT_AMPLITUDE)
                    )
                }
            } catch (_: Exception) {
                // Ignore on devices without vibration hardware
            }
        }

        @JavascriptInterface
        fun openWifiSettings() {
            runOnUiThread {
                try {
                    val intent = Intent(Settings.ACTION_WIFI_SETTINGS).apply {
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    }
                    startActivity(intent)
                } catch (_: Exception) {
                    try {
                        startActivity(Intent(Settings.ACTION_SETTINGS))
                    } catch (_: Exception) {
                        // Ignore if settings cannot be opened
                    }
                }
            }
        }

        @JavascriptInterface
        fun getWifiSsid(): String {
            return try {
                var rawSsid: String? = null
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    val net = boundWifiNetwork ?: connectivityManager?.activeNetwork
                    val caps = net?.let { connectivityManager?.getNetworkCapabilities(it) }
                    val wifiInfo = caps?.transportInfo as? WifiInfo
                    rawSsid = wifiInfo?.ssid
                }
                if (rawSsid.isNullOrBlank() || rawSsid == WifiManager.UNKNOWN_SSID) {
                    @Suppress("DEPRECATION")
                    val wifiManager = applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
                    @Suppress("DEPRECATION")
                    rawSsid = wifiManager?.connectionInfo?.ssid
                }
                val cleaned = rawSsid?.trim()?.removeSurrounding("\"") ?: ""
                if (cleaned.isBlank() || cleaned.equals("<unknown ssid>", ignoreCase = true)) {
                    ""
                } else {
                    cleaned
                }
            } catch (_: Exception) {
                ""
            }
        }

        @JavascriptInterface
        fun isNativeApp(): Boolean = true
    }
}
