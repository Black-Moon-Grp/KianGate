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
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

class KianGateVpnService : VpnService() {

    private var vpnInterface: ParcelFileDescriptor? = null
    private var xrayProcess: Process? = null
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
        val serverHost = intent.getStringExtra(EXTRA_SERVER_HOST) ?: return START_NOT_STICKY
        val exitPort = intent.getIntExtra(EXTRA_EXIT_PORT, 21000)
        val xrayUuid = intent.getStringExtra(EXTRA_XRAY_UUID) ?: return START_NOT_STICKY
        val certPin = intent.getStringExtra(EXTRA_CERT_PIN) ?: ""

        startForegroundNotification("Connected: $exitName")

        val builder = Builder()
            .setSession("KianGate - $exitName")
            .addAddress("10.88.0.2", 30)
            .addDnsServer("1.1.1.1")
            .addRoute("0.0.0.0", 0)
            .addDisallowedApplication(packageName)

        vpnInterface = builder.establish()
        isRunning = true

        startNativeXray(serverHost, exitPort, xrayUuid, certPin)
        startHeartbeat(serverUrl, token, sessionId, certPin)
        return START_STICKY
    }

    private fun startNativeXray(host: String, port: Int, uuid: String, certPin: String) {
        val xrayBin = File(applicationInfo.nativeLibraryDir, "libxray.so")
        if (!xrayBin.exists()) return

        val stream = JSONObject().apply {
            put("network", "tcp")
            if (certPin.isNotBlank()) {
                put("security", "tls")
                put("tlsSettings", JSONObject().apply {
                    put("serverName", "KianGate")
                    put("pinnedPeerCertSha256", certPin)
                    put("verifyPeerCertByName", "KianGate")
                })
            } else {
                put("security", "none")
            }
        }
        val cfg = JSONObject().apply {
            put("log", JSONObject().put("loglevel", "warning"))
            put("inbounds", JSONArray().apply {
                put(JSONObject().apply {
                    put("listen", "127.0.0.1"); put("port", 10818); put("protocol", "socks")
                    put("settings", JSONObject().put("auth", "noauth").put("udp", true))
                })
                put(JSONObject().apply {
                    put("listen", "127.0.0.1"); put("port", 10819); put("protocol", "http")
                })
            })
            put("outbounds", JSONArray().apply {
                put(JSONObject().apply {
                    put("tag", "proxy"); put("protocol", "vless")
                    put("settings", JSONObject().put("vnext", JSONArray().put(JSONObject().apply {
                        put("address", host); put("port", port)
                        put("users", JSONArray().put(JSONObject().put("id", uuid).put("encryption", "none")))
                    })))
                    put("streamSettings", stream)
                })
                put(JSONObject().put("tag", "direct").put("protocol", "freedom"))
            })
            put("routing", JSONObject().apply {
                put("domainStrategy", "IPIfNonMatch")
                put("rules", JSONArray().apply {
                    put(JSONObject().put("type", "field").put("domain", JSONArray().put("domain:.ir")).put("outboundTag", "direct"))
                    put(JSONObject().put("type", "field").put("network", "tcp,udp").put("outboundTag", "proxy"))
                })
            })
        }
        val cfgFile = File(filesDir, "xray_android.json")
        cfgFile.writeText(cfg.toString())
        try {
            xrayProcess?.destroy()
            xrayProcess = ProcessBuilder(xrayBin.absolutePath, "run", "-c", cfgFile.absolutePath)
                .redirectErrorStream(true)
                .start()
        } catch (_: Exception) {}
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
        try { xrayProcess?.destroy() } catch (_: Exception) {}
        xrayProcess = null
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
