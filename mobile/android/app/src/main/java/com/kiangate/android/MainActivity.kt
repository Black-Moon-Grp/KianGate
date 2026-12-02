package com.kiangate.android

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.net.VpnService
import android.os.Bundle
import android.provider.Settings
import android.text.InputType
import android.view.ViewGroup
import android.widget.*
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import kotlinx.coroutines.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.net.InetSocketAddress
import java.net.Socket

class MainActivity : AppCompatActivity() {

    private val scope = CoroutineScope(Dispatchers.Main + SupervisorJob())
    private var portal: PortalInfo? = null
    private var pendingExit: ExitNode? = null

    private lateinit var serverInput: EditText
    private lateinit var tokenInput: EditText
    private lateinit var statusText: TextView
    private lateinit var exitsContainer: LinearLayout

    private val vpnPermLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
        if (res.resultCode == Activity.RESULT_OK) {
            pendingExit?.let { startVpnForExit(it) }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences("kiangate_prefs", MODE_PRIVATE)

        val root = ScrollView(this).apply { setBackgroundColor(Color.parseColor("#020617")) }
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(40, 48, 40, 48)
        }

        val title = TextView(this).apply {
            text = "KianGate Mobile"
            textSize = 22f
            setTextColor(Color.WHITE)
        }
        statusText = TextView(this).apply {
            text = "Disconnected • Iran Direct Bypass Ready"
            textSize = 13f
            setTextColor(Color.parseColor("#94a3b8"))
            setPadding(0, 8, 0, 24)
        }

        serverInput = EditText(this).apply {
            hint = "Server URL (https://IP:8080)"
            setText(prefs.getString("server_url", ""))
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
        }
        tokenInput = EditText(this).apply {
            hint = "Client Token"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setText(prefs.getString("client_token", ""))
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
        }

        val btnRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val fetchBtn = Button(this).apply { text = "Fetch Exits" }
        val testBtn = Button(this).apply { text = "Test Ping" }
        val stopBtn = Button(this).apply { text = "Disconnect" }
        btnRow.addView(fetchBtn)
        btnRow.addView(testBtn)
        btnRow.addView(stopBtn)

        exitsContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 24, 0, 0)
        }

        layout.addView(title)
        layout.addView(statusText)
        layout.addView(serverInput)
        layout.addView(tokenInput)
        layout.addView(btnRow)
        layout.addView(exitsContainer)
        root.addView(layout, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        setContentView(root)

        fetchBtn.setOnClickListener { fetchExits() }
        testBtn.setOnClickListener { testAllExits() }
        stopBtn.setOnClickListener { stopVpn() }
    }

    private fun fetchExits() {
        val srv = serverInput.text.toString().trim().trimEnd('/')
        val tok = tokenInput.text.toString().trim()
        if (srv.isEmpty() || tok.isEmpty()) return

        getSharedPreferences("kiangate_prefs", MODE_PRIVATE).edit()
            .putString("server_url", srv)
            .putString("client_token", tok)
            .apply()

        val deviceId = Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID) ?: "android"
        statusText.text = "Authenticating..."

        scope.launch(Dispatchers.IO) {
            try {
                val body = JSONObject().apply {
                    put("token", tok)
                    put("device_id", deviceId)
                }.toString().toRequestBody("application/json".toMediaType())

                val req = Request.Builder()
                    .url("$srv/api/client-portal/auth")
                    .addHeader("X-KianGate-Client", "1")
                    .post(body)
                    .build()

                val respStr = SecureHttpClient.build().newCall(req).execute().use { r ->
                    if (!r.isSuccessful) throw RuntimeException("HTTP ${r.code}: ${r.body?.string()}")
                    r.body?.string() ?: "{}"
                }

                val j = JSONObject(respStr)
                val arr = j.getJSONArray("exits")
                val list = mutableListOf<ExitNode>()
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    list.add(
                        ExitNode(
                            id = o.getInt("id"),
                            name = o.getString("name"),
                            protocol = o.getString("protocol"),
                            exitPort = o.getInt("exit_port"),
                            serverHost = o.getString("server_host")
                        )
                    )
                }
                val rem = if (j.isNull("remaining_mb")) null else j.getDouble("remaining_mb")
                portal = PortalInfo(
                    username = j.getString("username"),
                    xrayUuid = j.getString("xray_uuid"),
                    sessionId = j.getString("session_id"),
                    tlsEnabled = j.optBoolean("tls_enabled", false),
                    tlsCertSha256 = j.optString("tls_cert_sha256", ""),
                    quotaMb = j.optDouble("quota_mb", 0.0),
                    usedMb = j.optDouble("used_mb", 0.0),
                    remainingMb = rem,
                    exits = list
                )
                withContext(Dispatchers.Main) {
                    statusText.text = "${portal!!.username} • Remaining: ${rem?.let { "$it MB" } ?: "Unlimited"} • ${list.size} exits"
                    renderExits()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { statusText.text = "Error: ${e.message}" }
            }
        }
    }

    private fun testAllExits() {
        val p = portal ?: return
        statusText.text = "Testing exits from phone..."
        scope.launch(Dispatchers.IO) {
            p.exits.take(60).map { ex ->
                async {
                    val t0 = System.currentTimeMillis()
                    try {
                        Socket().use { s ->
                            s.connect(InetSocketAddress(ex.serverHost, ex.exitPort), 3000)
                        }
                        ex.latencyMs = System.currentTimeMillis() - t0
                        ex.alive = true
                    } catch (_: Exception) {
                        ex.alive = false
                        ex.latencyMs = null
                    }
                }
            }.awaitAll()
            withContext(Dispatchers.Main) {
                statusText.text = "Ping test finished"
                renderExits()
            }
        }
    }

    private fun renderExits() {
        exitsContainer.removeAllViews()
        val p = portal ?: return
        p.exits.sortedBy { it.latencyMs ?: Long.MAX_VALUE }.take(50).forEach { ex ->
            val btn = Button(this).apply {
                val lat = ex.latencyMs?.let { "${it}ms" } ?: "-"
                text = "${ex.name} [${ex.protocol.uppercase()}] • $lat"
                setOnClickListener { connectExit(ex) }
            }
            exitsContainer.addView(btn)
        }
    }

    private fun connectExit(ex: ExitNode) {
        pendingExit = ex
        val prep = VpnService.prepare(this)
        if (prep != null) {
            vpnPermLauncher.launch(prep)
        } else {
            startVpnForExit(ex)
        }
    }

    private fun startVpnForExit(ex: ExitNode) {
        val p = portal ?: return
        val intent = Intent(this, KianGateVpnService::class.java).apply {
            action = KianGateVpnService.ACTION_START
            putExtra(KianGateVpnService.EXTRA_SERVER_URL, serverInput.text.toString().trim())
            putExtra(KianGateVpnService.EXTRA_TOKEN, tokenInput.text.toString().trim())
            putExtra(KianGateVpnService.EXTRA_SESSION_ID, p.sessionId)
            putExtra(KianGateVpnService.EXTRA_EXIT_NAME, ex.name)
            putExtra(KianGateVpnService.EXTRA_SERVER_HOST, ex.serverHost)
            putExtra(KianGateVpnService.EXTRA_EXIT_PORT, ex.exitPort)
            putExtra(KianGateVpnService.EXTRA_XRAY_UUID, p.xrayUuid)
            putExtra(KianGateVpnService.EXTRA_CERT_PIN, p.tlsCertSha256)
        }
        startService(intent)
        statusText.text = "Connected: ${ex.name}"
    }

    private fun stopVpn() {
        val p = portal
        val intent = Intent(this, KianGateVpnService::class.java).apply {
            action = KianGateVpnService.ACTION_STOP
            putExtra(KianGateVpnService.EXTRA_SERVER_URL, serverInput.text.toString().trim())
            putExtra(KianGateVpnService.EXTRA_TOKEN, tokenInput.text.toString().trim())
            putExtra(KianGateVpnService.EXTRA_SESSION_ID, p?.sessionId ?: "")
            putExtra(KianGateVpnService.EXTRA_CERT_PIN, p?.tlsCertSha256 ?: "")
        }
        startService(intent)
        statusText.text = "Disconnected"
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }
}
