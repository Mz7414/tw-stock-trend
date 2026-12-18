package com.tw4d.tracker.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * 使用 Android Keystore 硬體級 AES-256-GCM 加密保存敏感資訊：
 * - FinMind API Token
 * - Gemini ADC 憑證 JSON（僅解密至記憶體環境變數，不落地明文檔案）
 * - 家中電腦 Wi-Fi 同步網址與配對碼
 */
class SecureVault(context: Context) {
    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    private fun getOrCreateKey(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        val existing = ks.getEntry(KEY_ALIAS, null) as? KeyStore.SecretKeyEntry
        if (existing != null) return existing.secretKey

        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        gen.init(spec)
        return gen.generateKey()
    }

    private fun encrypt(plain: String): String {
        if (plain.isEmpty()) return ""
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = cipher.iv
        val ciphertext = cipher.doFinal(plain.toByteArray(Charsets.UTF_8))
        val combined = ByteArray(iv.size + ciphertext.size)
        System.arraycopy(iv, 0, combined, 0, iv.size)
        System.arraycopy(ciphertext, 0, combined, iv.size, ciphertext.size)
        return Base64.encodeToString(combined, Base64.NO_WRAP)
    }

    private fun decrypt(encoded: String): String {
        if (encoded.isEmpty()) return ""
        return try {
            val combined = Base64.decode(encoded, Base64.NO_WRAP)
            if (combined.size <= IV_SIZE) return ""
            val iv = combined.copyOfRange(0, IV_SIZE)
            val ciphertext = combined.copyOfRange(IV_SIZE, combined.size)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, iv))
            String(cipher.doFinal(ciphertext), Charsets.UTF_8)
        } catch (_: Exception) {
            ""
        }
    }

    fun saveSecret(key: String, value: String) {
        if (value.isBlank()) {
            prefs.edit().remove(key).apply()
        } else {
            prefs.edit().putString(key, encrypt(value)).apply()
        }
    }

    fun getSecret(key: String): String {
        val raw = prefs.getString(key, "") ?: ""
        return decrypt(raw)
    }

    fun savePlain(key: String, value: String) {
        prefs.edit().putString(key, value).apply()
    }

    fun getPlain(key: String, default: String = ""): String {
        return prefs.getString(key, default) ?: default
    }

    var finmindToken: String
        get() = getSecret(K_FINMIND)
        set(v) = saveSecret(K_FINMIND, v.trim())

    var adcJson: String
        get() = getSecret(K_ADC_JSON)
        set(v) = saveSecret(K_ADC_JSON, v.trim())

    var geminiModel: String
        get() = getPlain(K_GEMINI_MODEL, "gemini-4-neon")
        set(v) = savePlain(K_GEMINI_MODEL, v.trim().ifEmpty { "gemini-4-neon" })

    var geminiProjectId: String
        get() = getPlain(K_GEMINI_PROJECT, "")
        set(v) = savePlain(K_GEMINI_PROJECT, v.trim())

    var syncHostUrl: String
        get() = getPlain(K_SYNC_URL, "")
        set(v) = savePlain(K_SYNC_URL, v.trim().trimEnd('/'))

    var syncPin: String
        get() = getSecret(K_SYNC_PIN)
        set(v) = saveSecret(K_SYNC_PIN, v.trim())

    var lastSyncTime: String
        get() = getPlain(K_LAST_SYNC, "尚未同步")
        set(v) = savePlain(K_LAST_SYNC, v)

    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "tw4d_secure_vault_aes256_v1"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val IV_SIZE = 12
        private const val PREFS_NAME = "tw4d_secure_prefs"

        private const val K_FINMIND = "sec_finmind_token"
        private const val K_ADC_JSON = "sec_gemini_adc_json"
        private const val K_GEMINI_MODEL = "plain_gemini_model"
        private const val K_GEMINI_PROJECT = "plain_gemini_project_id"
        private const val K_SYNC_URL = "plain_sync_url"
        private const val K_SYNC_PIN = "sec_sync_pin"
        private const val K_LAST_SYNC = "plain_last_sync"
    }
}
