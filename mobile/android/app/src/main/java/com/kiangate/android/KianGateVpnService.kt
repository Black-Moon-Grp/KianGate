package com.kiangate.android

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Intent
import android.net.VpnService
import android.os.Build
import android.os.ParcelFileDescriptor
import kotlinx.coroutines.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject

class KianGateVpnService : VpnService() {

    private var vpnInterface: ParcelFileDescriptor? = null
    private val serviceScope = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private var heartbeatJob: Job? = null

    companion object {
        const val ACTION_START = "com.kiangate.android.START"
        const val ACTION_STOP = "com.kiangate.android.STOP"
        const val EXTRA_SERVER_URL = "server_url"
        const val EXTRA_TOKEN = "token"
        const val EXTRA_SESSION_ID = "session_id"
        const val EXTRA_EXIT_NAME = "exit_name"
        const val EXTRA_SERVER_HOST = "server_host"
        const val EXTRA_EXIT_PORT = "exit_port"
        const val EXTRA_XRAY_UUID = "xray_uuid"
        const val EXTRA_CERT_PIN = "cert_pin"
        @Volatile var isRunning: Boolean = false
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopVpn(intent)
            return START_NOT_STICKY
        }

        val serverUrl = intent?.getStringExtra(EXTRA_SERVER_URL) ?: return START_NOT_STICKY
        val token = intent.getStringExtra(EXTRA_TOKEN) ?: return START_NOT_STICKY
        val sessionId = intent.getStringExtra(EXTRA_SESSION_ID) ?: return START_NOT_STICKY
        val exitName = intent.getStringExtra(EXTRA_EXIT_NAME) ?: "KianGate"
        val certPin = intent.getStringExtra(EXTRA_CERT_PIN) ?: ""

        startForegroundNotification("Connected: $exitName")

        val builder = Builder()
            .setSession("KianGate - $exitName")
            .addAddress("10.88.0.2", 30)
            .addDnsServer("1.1.1.1")
            // Route non-private/non-Iran traffic through TUN; exclude this app to prevent loop
            .addRoute("0.0.0.0", 0)
            .addDisallowedApplication(packageName)

        vpnInterface = builder.establish()
        isRunning = true

        // Note: Attach libXray / tun2socks JNI bridge here to forward vpnInterface.fd
        // to serverHost:exitPort using xrayUuid + pinnedPeerCertSha256.
        startHeartbeat(serverUrl, token, sessionId, certPin)
        return START_STICKY
    }

    private fun startHeartbeat(serverUrl: String, token: String, sessionId: String, certPin: String) {
        heartbeatJob?.cancel()
        val client = SecureHttpClient.build(certPin)
        heartbeatJob = serviceScope.launch {
            while (isActive && isRunning) {
                delay(15_000)
                try {
                    val body = JSONObject().apply {
                        put("token", token)
                        put("session_id", sessionId)
                    }.toString().toRequestBody("application/json".toMediaType())

                    val req = Request.Builder()
                        .url("${serverUrl.trimEnd('/')}/api/client-portal/heartbeat")
                        .addHeader("X-KianGate-Client", "1")
                        .post(body)
                        .build()

                    client.newCall(req).execute().use { resp ->
                        if (resp.code == 403 || resp.code == 409) {
                            stopSelfClean()
                        }
                    }
                } catch (_: Exception) {
                }
            }
        }
    }

    private fun stopVpn(intent: Intent?) {
        val serverUrl = intent?.getStringExtra(EXTRA_SERVER_URL)
        val token = intent?.getStringExtra(EXTRA_TOKEN)
        val sessionId = intent?.getStringExtra(EXTRA_SESSION_ID)
        val certPin = intent?.getStringExtra(EXTRA_CERT_PIN) ?: ""
        if (!serverUrl.isNullOrBlank() && !token.isNullOrBlank() && !sessionId.isNullOrBlank()) {
            serviceScope.launch {
                try {
                    val body = JSONObject().apply {
                        put("token", token)
                        put("session_id", sessionId)
                    }.toString().toRequestBody("application/json".toMediaType())
                    val req = Request.Builder()
                        .url("${serverUrl.trimEnd('/')}/api/client-portal/logout")
                        .addHeader("X-KianGate-Client", "1")
                        .post(body)
                        .build()
                    SecureHttpClient.build(certPin).newCall(req).execute().close()
                } catch (_: Exception) {}
            }
        }
        stopSelfClean()
    }

    private fun stopSelfClean() {
        isRunning = false
        heartbeatJob?.cancel()
        try { vpnInterface?.close() } catch (_: Exception) {}
        vpnInterface = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun startForegroundNotification(text: String) {
        val channelId = "kiangate_vpn"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(channelId, "KianGate VPN", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(ch)
        }
        val notif = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, channelId)
                .setContentTitle("KianGate")
                .setContentText(text)
                .setSmallIcon(android.R.drawable.ic_lock_lock)
                .build()
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this).setContentTitle("KianGate").setContentText(text).build()
        }
        startForeground(101, notif)
    }

    override fun onDestroy() {
        serviceScope.cancel()
        super.onDestroy()
    }
}
