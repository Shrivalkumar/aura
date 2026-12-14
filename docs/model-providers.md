# Free-tier LLM API Providers: Reference for AURA Adapters

**Limits verified on: 2026-12-14**

Scope: free or no-cost access only, through plain HTTP (httpx). No vendor SDKs needed. Every provider here except Ollama's native API has an OpenAI-compatible `/chat/completions` endpoint.

Legend:
- **verified**: read on the provider's official docs, or on its public API (OpenRouter `/api/v1/models`), on the date above.
- **unverified**: not found in official docs. It may come from memory or third-party trackers. Check it before you rely on it.

Free-tier limits change often, and several providers now show per-account limits only in their consoles. The numbers below are a starting point. Your adapters should read rate-limit headers and back off on 429; don't hard-code these numbers.

---

## Summary table

| Provider | OpenAI-compatible base URL | Auth header | Free API usable today? | Embeddings |
|---|---|---|---|---|
| Google Gemini (AI Studio) | `https://generativelanguage.googleapis.com/v1beta/openai/` | `Authorization: Bearer $GEMINI_API_KEY` (native: `x-goog-api-key`) | Yes (data used for training) | Yes (`gemini-embedding-2`, 3072-d) |
| Groq | `https://api.groq.com/openai/v1` | `Authorization: Bearer $GROQ_API_KEY` | Yes (Free plan) | No |
| OpenRouter | `https://openrouter.ai/api/v1` | `Authorization: Bearer $OPENROUTER_API_KEY` | Yes, `:free` models only (50 RPD unless you have bought 10+ credits) | Yes (`nvidia/nemotron-3.5-embed-*:free`) |
| Cohere | `https://api.cohere.ai/compatibility/v1` (native: `https://api.cohere.com/v2`) | `Authorization: Bearer $COHERE_API_KEY` | Yes, trial key: 1,000 calls/month, not for production | Yes (`embed-v5.0-*`, 2048-d default) + rerank |
| Cerebras | `https://api.cerebras.ai/v1` | `Authorization: Bearer $CEREBRAS_API_KEY` (standard Bearer; header name not shown in the docs page read) | Partly: "Free Trial" limits are documented, but the pricing page describes a one-time $5 credit that needs a payment method and expires after 30 days | No |
| Mistral (La Plateforme / AI Studio) | `https://api.mistral.ai/v1` | `Authorization: Bearer $MISTRAL_API_KEY` | **No.** Official docs say Free mode API calls return HTTP 402 (code 2314) until pay-as-you-go is enabled | Yes (`mistral-embed`, 1024-d), paid only |
| Ollama (local) | `http://localhost:11434/v1/` | Any placeholder key (ignored) | Yes (local hardware) | Yes (`/api/embed` or `/v1/embeddings`) |

---

## 1. Google Gemini API (AI Studio)

Sources:
- https://aistudio.google.com/docs/openai (OpenAI compatibility; `ai.google.dev/gemini-api/docs/*` now 301-redirects here)
- https://aistudio.google.com/docs/models
- https://aistudio.google.com/docs/models/gemini-4-hydrogen , https://aistudio.google.com/docs/models/gemini-3.8-flash , https://aistudio.google.com/docs/models/gemini-3.5-flash-lite
- https://aistudio.google.com/docs/rate-limits
- https://aistudio.google.com/docs/pricing
- https://aistudio.google.com/docs/terms
- https://aistudio.google.com/docs/embeddings
- https://aistudio.google.com/docs/troubleshooting

### 1.1 Eligibility and terms (verified)
- Free tier: "Active project or free trial; some projects need verification." A 403 with `FREE_TIER_VERIFICATION_REQUIRED` can occur.
- Limits apply **per project**, not per API key. RPD resets at midnight Pacific.
- **Unpaid Services terms:** Google uses prompts and responses to "provide, improve, and develop" products and ML technologies. Human reviewers may read inputs and outputs, after the data is disconnected from your account. "Do not submit sensitive, confidential, or personal information to the Unpaid Services."
- You must be 18+. **EEA/Switzerland/UK:** "You may use only Paid Services when making API Clients available to users in the European Economic Area." This matters if AURA ships a hosted client. It matters less for a self-hosted, BYO-key client, but check that yourself.
- Free tier is available for (pricing page): `gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-embedding-2`, `gemini-embedding-001`, Gemma 4. **No free tier** for `gemini-4-carbon` or `gemini-4-neon`. Batch/Flex are not free.

### 1.2 Rate limits (free tier)
- **Unverified for the main text models.** The official rate-limits page now publishes free-tier numbers only for a few specialty models, for example `gemini-decision-1`: 200 RPM / 50K TPM / 10K RPD, and `gemini-transcribe-1`: 30 RPM / 100K TPM / 300 RPD. It says per-model limits are shown in AI Studio at https://aistudio.google.com/rate-limit (requires login).
- Preview and experimental models have tighter limits. Limits "are not guaranteed."
- Action: read your project's limits in AI Studio. Treat Gemini free-tier text models as low single- or double-digit RPM with a few hundred to a few thousand RPD until you have confirmed the real numbers.

### 1.3 Endpoint
- OpenAI-compatible: `POST https://generativelanguage.googleapis.com/v1beta/openai/chat/completions`, `Authorization: Bearer <key>`. The compatibility layer is labeled **beta**.
- Native: `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`, header `x-goog-api-key: <key>`.

### 1.4 Models (verified IDs)
| Use | Model ID | Context | Notes |
|---|---|---|---|
| Reasoning / planning | `gemini-4-hydrogen` | 1,048,576 (unified in+out); output 65,536 default | Free tier, standard tier only. Tools + structured output supported |
| Reasoning (alt) | `gemini-3.8-flash` | 1,048,576 in / 65,536 out | Free. Text/image/video/audio/PDF input |
| Fast action selection | `gemini-3.5-flash-lite` | 1,048,576 in / 65,536 out | Free. Fastest 3.5 model |
| Fast (alt) | `gemini-3.1-flash-lite` | unverified | Free |
| Vision | any of the above (all accept images) | | Images as base64 data URIs in `image_url` parts |
| Embeddings | `gemini-embedding-2` (multimodal), `gemini-embedding-001` (text) | 8,192 / 2,048 input tokens | 3072-d default |

Deprecated (do not use): `gemini-4-argon` (leaves Dec 15 2026), `gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-2.0-*`, `gemini-3-pro-preview`.

### 1.5 Tools / structured output (OpenAI-compatible)
- `tools` + `tool_choice`: supported (verified).
- `response_format`: supported. The docs show `client.beta.chat.completions.parse` with a Pydantic schema, which sends `{"type":"json_schema","json_schema":{...}}` on the wire. The docs don't name `json_schema` explicitly, so the raw-httpx shape is **inferred, not verified**. Test it.
- Gotchas: **reasoning can't be disabled on Gemini 3/4 models** (`reasoning_effort: "none"` works only on 2.5). Don't send `reasoning_effort` together with `thinking_level`/`thinking_budget` (via `extra_body`). Expect added latency and token use from thinking on the "fast" path.

### 1.6 Embeddings
- OpenAI-compatible: `POST .../v1beta/openai/embeddings` with `{"model":"gemini-embedding-2","input":[...]}` (supported per the compatibility docs. Whether `dimensions` is honored there is unverified).
- Native (verified): `POST https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-2:embedContent`
  ```json
  {"model":"models/gemini-embedding-2","content":{"parts":[{"text":"..."}]},"output_dimensionality":768}
  ```
  Batch: `:batchEmbedContents` with `{"requests":[{"model":"models/gemini-embedding-2","content":{...}}, ...]}`. Response: `{"embeddings":[{"values":[...]}]}` (single: `{"embedding":{"values":[...]}}`; raw shape not shown in docs, inferred from SDK).
- Dimensions: default 3072. `output_dimensionality` 128–3072 (recommended 768/1536/3072). `gemini-embedding-2` auto-normalizes truncated vectors. `-001` needs manual L2 normalization for sizes other than 3072.
- `gemini-embedding-2` does **not** accept `task_type`. Put a prefix in the text instead: `task: search result | query: ...` or `title: ... | text: ...`. `-001` uses `taskType` (RETRIEVAL_QUERY, RETRIEVAL_DOCUMENT, ...). The two embedding spaces are incompatible.

### 1.7 Rate-limit errors
- `429 RESOURCE_EXHAUSTED`: retry with exponential backoff and jitter. Google's SDK retries 4x, starting at ~1s with a 60s cap. The troubleshooting page doesn't document a `retry-after` header. A `google.rpc.RetryInfo.retryDelay` in the error body is **unverified**. Parse it if present.
- `503 UNAVAILABLE` is retryable. `403 PERMISSION_DENIED` and `400` are not.

---

## 2. Groq

Sources:
- https://console.groq.com/docs/openai
- https://console.groq.com/docs/models
- https://console.groq.com/docs/rate-limits
- https://console.groq.com/docs/structured-outputs
- https://console.groq.com/docs/tool-use
- https://console.groq.com/docs/vision

### 2.1 Eligibility and terms
- A Free plan exists: there is a "Free Plan Limits" tab on the rate-limits page. Free-plan data-retention/training terms were **unverified** in this pass. Check Groq's privacy policy and data-controls settings.

### 2.2 Rate limits
The official table is labeled "base limits for the Developer plan". The Free-plan tab contents didn't render. Third-party trackers report the **same numbers for the Free plan**. Treat them as the likely free limits, **partially verified**:

| Model ID | RPM | RPD | TPM | TPD |
|---|---|---|---|---|
| `openai/gpt-oss-120b` | 30 | 1,000 | 8,000 | 200,000 |
| `openai/gpt-oss-20b` | 30 | 1,000 | 8,000 | 200,000 |
| `qwen/qwen3.8-27b` | 30 | 1,000 | 8,000 | 200,000 |
| `llama-3.3-70b-versatile`, `llama-3.1-8b-instant` | not in table (unverified) | | | |

The 8K TPM cap matters most. A single large planning prompt can use up a full minute's budget.

### 2.3 Endpoint
`POST https://api.groq.com/openai/v1/chat/completions`, `Authorization: Bearer <key>`.
These are rejected with 400: `logprobs`, `logit_bias`, `top_logprobs`, `messages[].name`. `n` must be 1. `temperature: 0` is converted to 1e-8.

### 2.4 Models (verified)
| Use | Model ID | Context | Max output |
|---|---|---|---|
| Reasoning / planning | `openai/gpt-oss-120b` | 131,072 | 65,536 |
| Fast action selection | `openai/gpt-oss-20b` or `llama-3.1-8b-instant` | 131,072 | 65,536 / 131,072 |
| General | `llama-3.3-70b-versatile` | 131,072 | 32,768 |
| Vision | `qwen/qwen3.8-27b` (preview; max 3 images, 20MB URL images) | 131,072 | 16,384 |
| Embeddings | **none offered** | | |

`qwen/qwen3.8-27b`, `minimaxai/minimax-m2.7`, and `meta-models/muse-spark-open` are **preview** ("evaluation only"). Muse Spark is limited-access.

### 2.5 Tools / structured output
- "All models hosted on Groq support tool use." **Parallel tool calls are NOT supported on `openai/gpt-oss-*`.** They are supported on Llama and Qwen models.
- `response_format: {"type":"json_schema", "json_schema":{"name":..., "strict":true, "schema":...}}`: strict mode only on `openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`, and `meta-models/muse-spark-open`. Strict requires every property in `required`, `additionalProperties:false`, and optional fields written as `["type","null"]` unions.
- **Structured outputs can't be combined with streaming or with tools.** Use separate calls.
- `json_object` works on all models but needs "JSON" in the prompt, and can sometimes error.
- `llama-3.*`: json_schema not listed. Use `json_object` or tools.

### 2.6 Embeddings
None. Route embeddings elsewhere.

### 2.7 Rate-limit errors (verified)
- HTTP 429. `retry-after` (seconds) appears only on 429.
- Every response carries `x-ratelimit-limit-requests` / `x-ratelimit-remaining-requests` (these count **RPD**), `x-ratelimit-limit-tokens` / `x-ratelimit-remaining-tokens` (these count **TPM**), plus `x-ratelimit-reset-requests` and `x-ratelimit-reset-tokens`.

---

## 3. OpenRouter (`:free` models)

Sources:
- https://openrouter.ai/docs/api-reference/overview
- https://openrouter.ai/docs/api-reference/limits
- https://openrouter.ai/docs/features/structured-outputs
- https://openrouter.ai/docs/api-reference/embeddings
- https://openrouter.ai/docs/guides/privacy/data-collection
- Live model data: `GET https://openrouter.ai/api/v1/models`, `GET https://openrouter.ai/api/v1/models/{id}/endpoints`, `GET https://openrouter.ai/api/v1/embeddings/models` (queried 2026-12-14)

### 3.1 Eligibility and terms
- Any account can call `:free` variants. A negative balance blocks free models with **402**.
- Privacy: OpenRouter itself doesn't store prompts unless you opt in. **Upstream providers of free endpoints may log or train on data**, depending on the provider. Per-endpoint `data_policy` was empty in the public API. Your account privacy settings (https://openrouter.ai/settings/privacy) control whether endpoints that may train can be used. If you exclude them, some `:free` models become unavailable (**unverified for each model**). Assume prompts sent to free models are not private.

### 3.2 Rate limits (verified)
- `:free` models: **20 RPM**, regardless of credits.
- **50 requests/day** if you have bought fewer than 10 credits in total. **1,000/day** once lifetime purchases reach 10 or more (a one-time ~$10 top-up). The count uses all-time purchases, not your current balance.
- Check daily usage with `GET /api/v1/key` (`free_model_daily_requests`).

### 3.3 Endpoint
`POST https://openrouter.ai/api/v1/chat/completions`, `Authorization: Bearer <key>`. Optional headers: `HTTP-Referer`, `X-OpenRouter-Title` (or `X-Title`).

### 3.4 Free models available on 2026-12-14 (verified via API)
| Use | Model ID | Context | tools | response_format / structured_outputs | Image in |
|---|---|---|---|---|---|
| Reasoning / planning | `nvidia/nemotron-3-ultra-550b-a55b:free` | 1,000,000 | yes | **no** | no |
| Reasoning + structured | `meta/muse-ember-1.1:free` | 1,048,576 | yes | yes / yes | yes |
| Fast action selection | `nvidia/nemotron-3.5-lightning:free` (3B active) | 1,000,000 | yes | **no** | no |
| Fast (alt) | `google/gemma-4-26b-a4b-it:free` | 262,144 | yes | yes (json_object; no `structured_outputs` flag) | yes |
| Vision | `nvidia/nemotron-3.5-super-vl:free` | 1,000,000 | yes | yes / yes | yes |
| Vision (alt) | `google/gemma-4-31b-it:free` | 262,144 | yes | response_format only | yes |
| Embeddings | `nvidia/nemotron-3.5-embed-8b:free`, `nvidia/nemotron-3.5-embed-1b:free` | 32,768 | n/a | n/a | yes (multimodal) |

The free model list changes often. Re-query `/api/v1/models` at startup and filter on `id.endswith(":free")` and `supported_parameters`. Avoid `~.../...-latest:free` aliases if you need reproducible behavior.

### 3.5 Tools / structured output
- `tools`, `tool_choice` (`none`/`auto`/specific): OpenAI shape.
- `response_format`: `json_object` or `{"type":"json_schema","json_schema":{"name","strict","schema"}}`. Support is **per endpoint**. Send `"provider":{"require_parameters":true}` to route only to endpoints that support every parameter you sent. Without it, a parameter may be silently ignored. With `strict:true`, some providers only approximate the schema.
- An unsupported `response_format` makes the request fail. Check `supported_parameters` before you send it.

### 3.6 Embeddings
`POST https://openrouter.ai/api/v1/embeddings` with `{"model": "...", "input": "str" | ["..."], "input_type"?: "query"|"document", "encoding_format"?: "float"}`. Response: OpenAI shape, `{"data":[{"embedding":[...],"index":0}], "usage":{...}}`.
Dimension of `nvidia/nemotron-3.5-embed-*` is **unverified**. Read `len(embedding)` from a probe call and store it with your vector index.

### 3.7 Rate-limit errors (verified)
429 with `"error_type": "rate_limit_exceeded"`, headers `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and `Retry-After` when the upstream provider supplies one. 402 means a negative balance. The error body is `{"error":{"code":<int>,"message":...,"metadata":{...}}}`.

---

## 4. Cohere (trial key: embeddings, rerank, chat)

Sources:
- https://docs.cohere.com/docs/rate-limits
- https://docs.cohere.com/docs/going-live
- https://docs.cohere.com/docs/compatibility-api
- https://docs.cohere.com/docs/models
- https://docs.cohere.com/reference/embed
- https://docs.cohere.com/reference/rerank

### 4.1 Eligibility and terms
- Trial keys are free and rate limited. To "serve Cohere in production" you need a Production key, so **trial keys are for evaluation and development**. The docs page read didn't state whether trial data is used for training (**unverified**).

### 4.2 Rate limits (trial, verified)
| Endpoint | Trial limit |
|---|---|
| Chat | 20 req/min |
| Embed | 2,000 inputs/min (images: 5/min) |
| Rerank | 10 req/min |
| **All endpoints** | **1,000 calls/month total** |

The 1,000/month cap makes Cohere unsuitable as a primary chat provider. Use it only for batched embeddings and rerank.

### 4.3 Endpoints
- OpenAI-compatible: `https://api.cohere.ai/compatibility/v1` (`/chat/completions`, `/embeddings`), `Authorization: Bearer <key>`.
- Native v2: `https://api.cohere.com/v2/chat`, `/v2/embed`, `/v2/rerank`, same Bearer auth.

### 4.4 Models (verified)
| Use | Model ID | Context |
|---|---|---|
| Reasoning | `command-a-reasoning-08-2025` or `command-a-plus-05-2026` | 256K / 128K |
| Fast | `command-r7b-12-2024` | 128K |
| Vision | `command-a-vision-07-2025` or `command-a-plus-05-2026` | 128K |
| Embeddings | `embed-v5.0-fast`, `embed-v5.0-pro` (multimodal) | 128K; dims 256/512/768/1024/1536/**2048 default** |
| Rerank | `rerank-v5.0-fast`, `rerank-v5.0-pro` | 32K |

### 4.5 Tools / structured output (compat endpoint)
- `tools` supported. The docs mention `strict` but don't list it among supported params, so treat it as unverified. `parallel_tool_calls`, `n`, `store`, `metadata`, and `service_tier` are **unsupported**.
- `response_format`: the documented shape is `{"type":"json_object","schema":{...}}`, **not** OpenAI's `json_schema` wrapper. `json_schema` support is unverified. Write a Cohere-specific mapping.
- `reasoning_effort` accepts only `none` | `high`.

### 4.6 Embeddings
- Native (preferred): `POST https://api.cohere.com/v2/embed`
  ```json
  {"model":"embed-v5.0-fast","input_type":"search_document","texts":["..."],"embedding_types":["float"],"output_dimension":1024}
  ```
  `input_type` is required (`search_document` | `search_query` | `classification` | `clustering` | `image`). Max **96 texts** per call. Response: `{"id":..., "embeddings":{"float":[[...], ...]}, "texts":[...], "meta":{...}}`. Note that vectors sit under `embeddings.float`, not OpenAI's `data[]`.
- Compat `/embeddings`: OpenAI shape, but `dimensions` is **unsupported** (you get the 2048-d default).
- Rerank: `POST https://api.cohere.com/v2/rerank` with `{"model":"rerank-v5.0-fast","query":"...","documents":["..."],"top_n":5}` returns `{"results":[{"index":i,"relevance_score":0..1}], ...}`. At most ~1,000 docs per request.

### 4.7 Rate-limit errors
429 on limit (standard). Cohere's docs don't document header names or retry hints (**unverified**). Use exponential backoff.

---

## 5. Cerebras

Sources:
- https://inference-docs.cerebras.ai/support/rate-limits
- https://inference-docs.cerebras.ai/models/overview
- https://inference-docs.cerebras.ai/resources/openai
- https://inference-docs.cerebras.ai/capabilities/structured-outputs
- https://www.cerebras.ai/pricing

### 5.1 Eligibility and terms
- **Conflicting signals.** The rate-limits docs publish "Free Trial" limits (below). The pricing page describes a **one-time $5 promotional credit that requires adding a payment method, expires 30 days after activation**, and pauses API access when used up. One tier is marked "for development, evaluation, and experimentation; not intended for production use." Treat Cerebras as **trial-only, not a permanent free tier**. Data/training terms: **unverified**.
- `inkling-2-small` is available for evaluation until **2027-01-13**.

### 5.2 Rate limits (Free Trial, verified)
| Model ID | RPM | Uncached TPM | Total TPM | TPH | TPD |
|---|---|---|---|---|---|
| `qwen-3.8-27b` | 300 | 150K | 750K (temporarily raised) | none | none |
| `gpt-oss-120b` | 5 | 30K | 90K | 1M | 1M |
| `inkling-2-small` | 15 | 30K | 150K | 1M | 1M |

Limits use a continuous token bucket. A request can be rejected **before** it runs if input tokens plus `max_completion_tokens` would exceed the remaining quota, so set `max_completion_tokens` tight.

### 5.3 Endpoint
`POST https://api.cerebras.ai/v1/chat/completions`, Bearer auth. Only `n: 1`. External HTTPS image URLs are **not** supported, so send base64 PNG/JPEG data URIs. Cerebras-specific `reasoning_format` and `clear_thinking` go in the JSON body (`extra_body` in the OpenAI SDK).

### 5.4 Models (verified)
| Use | Model ID | Context (free / paid) |
|---|---|---|
| Reasoning / planning | `gpt-oss-120b` (but only 5 RPM free) | 65K / 131K |
| Fast action selection (best free throughput) | `qwen-3.8-27b` | 64K / 128K |
| Vision | `inkling-2-small` (preview; 2 images/request, 10 MiB payload) | 64K / 256K |
| Embeddings | none | |

### 5.5 Tools / structured output
- Tool calling supported. Images in tool results work on some models. The full assistant message must come directly before its tool results.
- `response_format` json_schema with `strict:true` (constrained decoding) on `inkling-2-small`, `qwen-3.8-27b`, `gpt-oss-120b`. Strict rules: root object with `properties`, `additionalProperties:false` everywhere, `items` on every array. **Not supported:** recursive schemas, external `$ref`, `oneOf`/`allOf`/`not`, `pattern`, `format`, `minItems`/`maxItems`, `patternProperties`. Max 5,000 chars of schema, depth 10, 500 properties. `qwen-3.8-27b` strict tool schemas reject `minLength`/`maxLength`.
- **`gpt-oss-120b` rejects requests that combine `tools` and `response_format`.** Use two steps.
- On `gpt-oss-120b`, `system` and `developer` roles both get developer priority.

### 5.6 Embeddings
None.

### 5.7 Rate-limit errors
429. The message says whether the uncached or total token limit was hit. The docs don't list rate-limit response headers (**unverified**).

---

## 6. Mistral (La Plateforme / "AI Studio")

Sources:
- https://docs.mistral.ai/deployment/ai-studio/tier
- https://docs.mistral.ai/getting-started/models/compare
- https://docs.mistral.ai/getting-started/models/
- https://docs.mistral.ai/inference/embeddings/text-embeddings
- https://docs.mistral.ai/inference/conversations/structured-output/custom
- Third-party context (not authoritative): https://www.aifreeapi.com/en/posts/mistral-api-free-tier , https://pricingsaas.com/news/article/mistral-removed-pro-s-bundled-api-credits

### 6.1 Eligibility and terms
- **The free API tier is effectively gone (verified on the official tier page).** "Free mode" lets you create API keys, but **model requests such as chat completions fail with HTTP 402 (code 2314)** until you enable pay-as-you-go with prepaid credits, or move to Pro/Team. The old "Experiment" plan (1 RPS, ~500K TPM, ~1B tokens/month, phone verification, opt-in to training) no longer appears in official docs. Trackers report its $10/month credit was removed around October 2026.
- **Recommendation:** don't count Mistral as a free provider. Keep an adapter for users with paid keys.

### 6.2 Rate limits
Per model: TPM and RPS, shown in Admin Panel > Rate limits (https://admin.mistral.ai/plateforme/limits). No published fixed figures.

### 6.3 Endpoint (verified)
`POST https://api.mistral.ai/v1/chat/completions`, `Authorization: Bearer $MISTRAL_API_KEY`.

### 6.4 Models
| Use | Model ID | Notes |
|---|---|---|
| Reasoning / planning | `mistral-large-latest` (= `mistral-large-4`) | Image input, tools, structured output (verified). Context unverified |
| Fast | `mistral-small-latest` (= `mistral-small-2603`) | Image input, tools, structured output (verified). Context unverified |
| Vision | `mistral-small-latest` / `mistral-large-latest` | Image-input icon shown on the compare page |
| Embeddings | `mistral-embed` | 1024-d (verified) |

`mistral-medium-latest` / Mistral Medium 3.5 is deprecated (Oct 31 2026). Ministral 3 API IDs are unverified.

### 6.5 Tools / structured output
- Tools: supported on Large 4 and Small 4.
- `response_format: {"type":"json_schema","json_schema":{"name":"...","strict":true,"schema":{...}}}`: OpenAI shape. "All currently available models except codestral-mamba are supported." `json_object` mode also exists.

### 6.6 Embeddings (verified)
`POST https://api.mistral.ai/v1/embeddings`, `{"model":"mistral-embed","input":["..."]}` returns OpenAI shape `{"data":[{"object":"embedding","embedding":[...1024],"index":0}],"usage":{...}}`.

### 6.7 Errors
402 (Free mode with no PAYG: code 2314. Spend cap reached: code 2300). 429 for rate limits. Header names are **unverified**.

---

## 7. Ollama (local)

Sources:
- https://docs.ollama.com/api/openai-compatibility
- https://docs.ollama.com/capabilities/embeddings
- https://docs.ollama.com/capabilities/structured-outputs
- https://docs.ollama.com/capabilities/tool-calling
- https://docs.ollama.com/context-length
- https://ollama.com/library/gemma4 , /qwen3.8 , /gpt-oss , /embeddinggemma , /nomic-embed-text , /qwen3-embedding

### 7.1 Eligibility and terms
Free. Runs on your own hardware, and data stays local. Ollama Cloud (`https://ollama.com/v1`, `OLLAMA_API_KEY`) is a separate hosted service. **Ollama Cloud does not support structured outputs.**

### 7.2 Rate limits
None locally. You are bound by hardware. Concurrency is controlled by `OLLAMA_NUM_PARALLEL` (env var name from memory, unverified in this pass).

### 7.3 Endpoint
- OpenAI-compatible: `http://localhost:11434/v1/chat/completions`. Send any placeholder bearer, for example `Authorization: Bearer ollama`.
- Native: `http://localhost:11434/api/chat`, `/api/embed`.
- Unsupported on `/v1/chat/completions`: **`tool_choice`**, `logprobs`, `logit_bias`, `user`, `n`, and **image URLs** (vision accepts base64 data URIs only).

### 7.4 Models (verified to exist in the Ollama library)
| Use | Model tag | Context (library page) | Notes |
|---|---|---|---|
| Reasoning / planning | `qwen3.8:27b` (18GB) or `gpt-oss:20b` (14GB) | 256K / 128K | tools + thinking. qwen3.8 also accepts images |
| Fast action selection | `gemma4:e4b` or `gemma4:12b` | 128K | Text + image |
| Vision | `qwen3.8:27b`, `gemma4:12b` | 256K / 128K | base64 only |
| Embeddings | `embeddinggemma` (300M, 2K ctx), `nomic-embed-text` (137M, 2K ctx), `qwen3-embedding:0.6b`/`:4b`/`:8b` (40K ctx) | | Dims: embeddinggemma 768, nomic-embed-text 768, qwen3-embedding 1024/2560/4096 (**from model cards, unverified on Ollama pages**) |

**Context gotcha:** The default context depends on VRAM: **4K under 24 GiB**, 32K for 24–48 GiB, 256K for 48 GiB and up. The OpenAI-compatible API has **no field for context length**. Set `OLLAMA_CONTEXT_LENGTH=32768 ollama serve`, create a Modelfile with `PARAMETER num_ctx`, or use native `/api/chat` with `"options":{"num_ctx":32768}`. Ollama recommends at least 64K for agents. Without this, long agent prompts are **silently truncated**.

### 7.5 Tools / structured output
- Tools: supported, including parallel calls and streamed `tool_calls` (examples use `qwen3`). `tool_choice` is unsupported on `/v1`, so you can't force a tool call there.
- Structured output: native `"format": <JSON schema>` on `/api/chat` (verified). `/v1` accepts `response_format`, but the docs don't confirm whether `json_schema` and `json_object` are both handled. **Prefer native `format`** in the adapter, or test `json_schema` on `/v1` before you rely on it.

### 7.6 Embeddings
- Native: `POST http://localhost:11434/api/embed` with `{"model":"embeddinggemma","input":"str"|["..."]}` returns `{"embeddings":[[...], ...]}` (L2-normalized).
- OpenAI-compatible: `POST /v1/embeddings` (OpenAI shape. Token-array input is unsupported).

### 7.7 Errors
Not applicable for rate limits. Expect connection refused when the server is down, and 404 when the model hasn't been pulled (`ollama pull <tag>`).

---

## Recommended default routing (free keys only)

Assumptions: the user has free keys for Gemini, Groq, OpenRouter, and Cohere (trial), and optionally Ollama. Cerebras is trial-only. **Mistral has no free API.** Each entry lists the primary route, then fallbacks in order.

| Capability | Primary | Fallback 1 | Fallback 2 | Why |
|---|---|---|---|---|
| **Planning** (strong reasoning) | Gemini `gemini-4-hydrogen` | Groq `openai/gpt-oss-120b` | OpenRouter `nvidia/nemotron-3-ultra-550b-a55b:free` | 1M context, tools + structured output. Groq is fast but capped at 8K TPM |
| **Action selection** (fast/cheap, tool calls) | Groq `openai/gpt-oss-20b` (`llama-3.1-8b-instant` if you need parallel tool calls) | Gemini `gemini-3.5-flash-lite` | Cerebras `qwen-3.8-27b` (300 RPM, trial) / Ollama `gemma4:e4b` | Lowest latency. 1K RPD on Groq |
| **Vision** (screenshots) | Gemini `gemini-3.8-flash` | OpenRouter `nvidia/nemotron-3.5-super-vl:free` | Groq `qwen/qwen3.8-27b` (preview) / Ollama `qwen3.8:27b` | Gemini handles images natively at 1M context. Nemotron VL is built for GUI screenshots |
| **Structured output** (strict json_schema) | Groq `openai/gpt-oss-120b` (strict:true, no tools in the same call) | Gemini `gemini-3.8-flash` | OpenRouter `meta/muse-ember-1.1:free` with `provider.require_parameters=true` | Groq strict mode is constrained decoding |
| **Summarization** (long input, cheap) | Gemini `gemini-3.5-flash-lite` | OpenRouter `nvidia/nemotron-3.5-lightning:free` | Ollama `gemma4:12b` (set num_ctx) | 1M context on free tiers |
| **Embeddings** | Gemini `gemini-embedding-2` with `output_dimensionality=768` | Ollama `embeddinggemma` (768-d, fully local) | Cohere `embed-v5.0-fast` with `output_dimension=768` (1,000 calls/month) / OpenRouter `nvidia/nemotron-3.5-embed-1b:free` | Pick **one** embedding model per index. Spaces are incompatible across models, so changing models means re-embedding |
| **Rerank** (optional) | Cohere `rerank-v5.0-fast` | none | | Only free rerank among these providers |

Privacy note for routing: Gemini free tier, and likely OpenRouter free endpoints, may use prompts for training or human review. Send anything sensitive (user files, credentials, personal data) **only to Ollama**, or to a paid key.

---

## Cross-provider adapter gotchas (OpenAI-compatible path)

1. **Tools + `response_format` in one call:** not supported on Groq structured outputs, rejected by Cerebras `gpt-oss-120b`, and per-endpoint on OpenRouter. Default to two calls: tool loop first, then a formatting call.
2. **Parallel tool calls:** Groq `gpt-oss-*` don't support them. Cohere rejects `parallel_tool_calls`. Ollama has no `tool_choice`. Don't depend on forced or parallel calls. Validate `tool_calls` and re-prompt when they're malformed.
3. **Schema dialect:** for portability, write schemas with all properties `required`, nullable unions for optional fields, `additionalProperties:false`, and no `oneOf`/`pattern`/`format`/`minItems`/`$ref`. That subset works with Groq strict, Cerebras strict, and OpenAI-style strict.
4. **Cohere's response_format** is `{"type":"json_object","schema":{...}}`, not `json_schema`. It needs a provider-specific mapping.
5. **Images:** Cerebras and Ollama accept **base64 data URIs only**. Always send base64.
6. **Unsupported params cause 400s:** Groq rejects `logprobs`, `logit_bias`, and `messages[].name`. Strip unknown fields per provider.
7. **Thinking tokens:** Gemini 3/4 can't turn thinking off. Budget for latency and tokens on "fast" routes.
8. **429 handling:** respect `retry-after` (Groq, OpenRouter). Track Groq's `x-ratelimit-remaining-tokens` (TPM) and `x-ratelimit-remaining-requests` (RPD). Gemini sends no documented header, so use backoff with jitter (1, 2, 4, 8s, cap 60s). Treat Mistral/OpenRouter **402** as a non-retryable "needs billing" error.
9. **Ollama context:** set `num_ctx` / `OLLAMA_CONTEXT_LENGTH`, or prompts are silently truncated at 4K on smaller GPUs.
10. **Model churn:** IDs here are as of 2026-12-14. `gemini-4-argon` is removed 2026-12-15, Cerebras `inkling-2-small` evaluation ends 2027-01-13, and OpenRouter `:free` models change frequently. Load model IDs from config, not code.
