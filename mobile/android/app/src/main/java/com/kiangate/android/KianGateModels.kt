package com.kiangate.android

import okhttp3.OkHttpClient
import java.security.MessageDigest
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

data class ExitNode(
    val id: Int,
    val name: String,
    val protocol: String,
    val exitPort: Int,
    val serverHost: String,
    var latencyMs: Long? = null,
    var alive: Boolean? = null
)

data class PortalInfo(
    val username: String,
    val xrayUuid: String,
    val sessionId: String,
    val tlsEnabled: Boolean,
    val tlsCertSha256: String,
    val quotaMb: Double,
    val usedMb: Double,
    val remainingMb: Double?,
    val exits: List<ExitNode>
)

object SecureHttpClient {
    /**
     * Builds an OkHttpClient that accepts KianGate's self-signed ECDSA server cert
     * (and verifies SHA-256 pinning when pinnedSha256 is provided).
     */
    fun build(pinnedSha256: String = ""): OkHttpClient {
        val trustManager = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
            override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                if (pinnedSha256.isNotBlank() && !chain.isNullOrEmpty()) {
                    val digest = MessageDigest.getInstance("SHA-256").digest(chain[0].encoded)
                    val hex = digest.joinToString("") { "%02x".format(it) }
                    if (!hex.equals(pinnedSha256, ignoreCase = true)) {
                        throw SecurityException("TLS certificate pin mismatch")
                    }
                }
            }
            override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
        }
        val sslContext = SSLContext.getInstance("TLS")
        sslContext.init(null, arrayOf<TrustManager>(trustManager), java.security.SecureRandom())
        return OkHttpClient.Builder()
            .sslSocketFactory(sslContext.socketFactory, trustManager)
            .hostnameVerifier { _, _ -> true }
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .build()
    }
}
