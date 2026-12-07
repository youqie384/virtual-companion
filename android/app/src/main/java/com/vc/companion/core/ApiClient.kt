package com.vc.companion.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class ApiException(message: String) : Exception(message)

class ApiClient(private val store: SettingsStore) {

    private val http = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(40, TimeUnit.SECONDS)
        .build()

    private val jsonType = "application/json; charset=utf-8".toMediaType()

    private fun url(path: String): String = store.serverUrl.trimEnd('/') + path

    private fun authRequest(path: String): Request.Builder {
        val token = store.userToken ?: store.credential ?: throw ApiException("设备尚未配对")
        return Request.Builder().url(url(path)).header("Authorization", "Bearer $token")
    }

    suspend fun claimPairing(token: String): JSONObject = withContext(Dispatchers.IO) {
        val body = JSONObject()
            .put("token", token.trim())
            .put("device_id", store.deviceId)
            .put("form_factor", "phone")
            .put("fw", "android-0.1.0")
            .toString()
            .toRequestBody(jsonType)
        execute(Request.Builder().url(url("/api/v1/pairing/claim")).post(body).build())
    }

    suspend fun pollPairing(pollToken: String): JSONObject = withContext(Dispatchers.IO) {
        execute(Request.Builder().url(url("/api/v1/pairing/poll/$pollToken")).get().build())
    }

    suspend fun chat(text: String): String = withContext(Dispatchers.IO) {
        val payload = JSONObject().put("text", text).toString().toRequestBody(jsonType)
        val response = execute(authRequest("/api/v1/chat").post(payload).build())
        response.optString("reply", "")
    }

    suspend fun history(): List<ChatMessage> = withContext(Dispatchers.IO) {
        val response = execute(authRequest("/api/v1/chat/history").get().build())
        val array = response.optJSONArray("messages") ?: JSONArray()
        (0 until array.length()).map { index ->
            val item = array.getJSONObject(index)
            ChatMessage(item.optString("role"), item.optString("content"), item.optLong("ts_ms"))
        }
    }

    suspend fun memories(): List<MemoryItem> = withContext(Dispatchers.IO) {
        val response = execute(authRequest("/api/v1/memory").get().build())
        val array = response.optJSONArray("memories") ?: JSONArray()
        (0 until array.length()).map { index ->
            val item = array.getJSONObject(index)
            MemoryItem(
                id = item.optString("id"),
                kind = item.optString("kind"),
                content = item.optString("content"),
                createdAtMs = item.optLong("created_at_ms"),
                layer = item.optString("layer", "long"),
                retention = item.optDouble("retention", 1.0),
                confidence = item.optDouble("confidence", 0.7),
            )
        }
    }

    suspend fun deleteMemory(memoryId: String): Unit = withContext(Dispatchers.IO) {
        execute(authRequest("/api/v1/memory/$memoryId").delete().build())
    }

    suspend fun commitments(): List<CommitmentItem> = withContext(Dispatchers.IO) {
        val response = execute(authRequest("/api/v1/commitments").get().build())
        val array = response.optJSONArray("commitments") ?: JSONArray()
        (0 until array.length()).map { index ->
            val item = array.getJSONObject(index)
            CommitmentItem(
                id = item.optString("id"),
                content = item.optString("content"),
                dueAtMs = item.optLong("due_at_ms").takeIf { !item.isNull("due_at_ms") },
                status = item.optString("status"),
                createdAtMs = item.optLong("created_at_ms"),
            )
        }
    }

    suspend fun completeCommitment(commitmentId: String): Unit = withContext(Dispatchers.IO) {
        execute(authRequest("/api/v1/commitments/$commitmentId/complete").post("{}".toRequestBody(jsonType)).build())
    }

    suspend fun confirmDraft(action: String, payloadJson: String, intentId: String? = null,
                             auto: Boolean = false): JSONObject =
        withContext(Dispatchers.IO) {
            val payload = if (payloadJson.isBlank()) JSONObject() else JSONObject(payloadJson)
            val body = JSONObject()
                .put("action", action)
                .put("payload", payload)
            intentId?.let { body.put("intent_id", it) }
            if (auto) body.put("auto", true)
            execute(authRequest("/api/v1/drafts/confirm").post(body.toString().toRequestBody(jsonType)).build())
        }

    suspend fun drafts(): List<DraftItem> = withContext(Dispatchers.IO) {
        val response = execute(authRequest("/api/v1/drafts").get().build())
        val array = response.optJSONArray("drafts") ?: JSONArray()
        (0 until array.length()).map { index ->
            val item = array.getJSONObject(index)
            DraftItem(
                id = item.optString("id"),
                deviceId = item.optString("device_id"),
                text = item.optString("text"),
                action = item.optString("action"),
                payloadJson = item.optJSONObject("payload")?.toString().orEmpty(),
                createdAtMs = item.optLong("created_at_ms"),
                expiresAtMs = item.optLong("expires_at_ms"),
            )
        }
    }

    suspend fun cancelDraft(intentId: String): Unit = withContext(Dispatchers.IO) {
        execute(authRequest("/api/v1/drafts/$intentId/cancel").post("{}".toRequestBody(jsonType)).build())
    }

    suspend fun deleteAccount(): Unit = withContext(Dispatchers.IO) {
        execute(authRequest("/api/v1/account/delete").post("{}".toRequestBody(jsonType)).build())
    }

    suspend fun onboarding(answers: Map<String, String>): Unit = withContext(Dispatchers.IO) {
        val objective = JSONObject()
        answers.forEach { (key, value) -> objective.put(key, value) }
        val payload = JSONObject().put("answers", objective).toString().toRequestBody(jsonType)
        execute(authRequest("/api/v1/onboarding").post(payload).build())
    }

    suspend fun discovery(): DiscoveryView = withContext(Dispatchers.IO) {
        val response = execute(authRequest("/api/v1/discovery").get().build())
        val signals = response.optJSONArray("signals") ?: JSONArray()
        val candidates = response.optJSONArray("candidates") ?: JSONArray()
        val policies = response.optJSONArray("policies") ?: JSONArray()
        DiscoveryView(
            note = response.optString("note"),
            signals = (0 until signals.length()).map { index ->
                val item = signals.getJSONObject(index)
                SignalView(
                    id = item.optString("signal_id"),
                    signature = joinArray(item.optJSONArray("signature")),
                    weight = item.optDouble("weight"),
                    sampleCount = item.optInt("sample_count"),
                    status = item.optString("status"),
                )
            },
            candidates = (0 until candidates.length()).map { index ->
                val item = candidates.getJSONObject(index)
                SignalView(
                    id = item.optString("id"),
                    signature = joinArray(item.optJSONArray("signature")),
                    weight = item.optDouble("lift"),
                    sampleCount = item.optInt("support"),
                    status = item.optString("status"),
                )
            },
            policies = (0 until policies.length()).map { index ->
                val item = policies.getJSONObject(index)
                val channels = item.optJSONObject("channel_prior") ?: JSONObject()
                val tones = item.optJSONObject("tone_prior") ?: JSONObject()
                SituationPolicyView(
                    situationId = item.optString("situation_id"),
                    label = item.optString("label"),
                    weight = item.optDouble("weight"),
                    sampleCount = item.optInt("sample_count"),
                    channel = maxKey(channels),
                    tone = maxKey(tones),
                )
            },
        )
    }

    suspend fun status(): StatusView = withContext(Dispatchers.IO) {
        val response = execute(authRequest("/api/v1/status").get().build())
        val devices = response.optJSONArray("devices") ?: JSONArray()
        val budget = response.optJSONObject("budget") ?: JSONObject()
        val situations = response.optJSONArray("situations") ?: JSONArray()
        val stateJson = response.optJSONObject("state")
        val prediction = response.optJSONObject("prediction_lead") ?: JSONObject()
        val state = stateJson?.let {
            MindStateView(
                energy = it.optDouble("energy"),
                cognitiveLoad = it.optDouble("cognitive_load"),
                socialBattery = it.optDouble("social_battery"),
                availability = it.optString("availability"),
                confidence = it.optDouble("confidence"),
                tsMs = it.optLong("ts_ms"),
            )
        }
        StatusView(
            devices = (0 until devices.length()).map { index ->
                val item = devices.getJSONObject(index)
                DeviceView(
                    id = item.optString("id"),
                    presence = item.optString("presence"),
                    formFactor = item.optString("form_factor"),
                    lastSeenMs = item.optLong("last_seen_ms"),
                )
            },
            state = state,
            budgetUsed = budget.optInt("global_used"),
            budgetCap = budget.optInt("global_cap"),
            situationCount = situations.length(),
            mqttConnected = response.optBoolean("mqtt_connected"),
            featuresVersion = response.optString("features_version"),
            predictionRatio = prediction.optDouble("ratio"),
            predictionMutations = prediction.optInt("mutations"),
        )
    }

    suspend fun evaluation(): EvaluationView? = withContext(Dispatchers.IO) {
        val response = execute(authRequest("/api/v1/evaluation").get().build())
        val latest = response.optJSONObject("latest") ?: return@withContext null
        EvaluationView(
            gate = response.optDouble("gate"),
            episodes = latest.optInt("episodes"),
            cd = latest.optInt("cd"),
            fa = latest.optInt("fa"),
            mn = latest.optInt("mn"),
            nr = latest.optInt("nr"),
            precision = latest.optDouble("precision"),
            recall = latest.optDouble("recall"),
            f1 = latest.optDouble("f1"),
            accuracy = latest.optDouble("accuracy"),
            falseAlarmRate = latest.optDouble("false_alarm_rate"),
            windowDays = latest.optInt("window_days", 14),
            tsMs = latest.optLong("ts_ms"),
        )
    }

    suspend fun renameSituation(situationId: String, label: String): Unit = withContext(Dispatchers.IO) {
        val payload = JSONObject().put("label", label).toString().toRequestBody(jsonType)
        execute(authRequest("/api/v1/situations/$situationId/rename").post(payload).build())
    }

    private fun execute(request: Request): JSONObject {
        http.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                if (response.code == 401 && store.userToken != null) {
                    throw ApiException("登录会话已过期，请在设置中重新配对")
                }
                throw ApiException("HTTP ${response.code}: ${text.take(200)}")
            }
            return if (text.isBlank()) JSONObject() else JSONObject(text)
        }
    }

    private fun joinArray(array: JSONArray?): String {
        if (array == null) return ""
        return (0 until array.length()).joinToString(" + ") { array.optString(it) }
    }

    private fun maxKey(obj: JSONObject): String {
        var best = ""
        var bestValue = -1.0
        val keys = obj.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            val value = obj.optDouble(key, 0.0)
            if (value > bestValue) {
                best = key
                bestValue = value
            }
        }
        return best
    }
}
