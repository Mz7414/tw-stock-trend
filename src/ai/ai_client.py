"""多後端 AI 客戶端：統一支援 none / llama_cpp / ollama / gemini，並可自由選擇模型。

Gemini 驗證支援兩種模式（預設改採 ADC 應用程式預設憑證）：
  1. auth_mode = "adc"（預設，推薦）：
     使用本機 Google Cloud Application Default Credentials（ADC）換發 Bearer Token，
     呼叫 Vertex AI Gemini REST API（可直接消耗 Google Cloud / AI Pro 免費額度）。
  2. auth_mode = "api_key"（選用備援）：
     使用 AI Studio API Key 呼叫 generativelanguage.googleapis.com。

安全與防呆邊界：
- 嚴禁將個人持股成本、張數或交易紀錄送出，僅傳送公開新聞、重訊與論壇文字。
- Token 與 API Key 僅透過 HTTP Header 傳遞，絕不寫入日誌或 URL Query。
- 若遇到網路錯誤、本地模型未啟動或 402/429 額度限制，優雅降級不中斷主報告產出。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

GEMINI_API_KEY_REST_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
VERTEX_GLOBAL_REST_URL = (
    "https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/"
    "publishers/google/models/{model}:generateContent"
)
VERTEX_REGIONAL_REST_URL = (
    "https://{location}-aiplatform.googleapis.com/v1/projects/{project}/locations/{location}/"
    "publishers/google/models/{model}:generateContent"
)
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"

# 簡易程序內 Access Token 快取，避免單次執行重複換發
_ADC_TOKEN_CACHE: Dict[str, Any] = {"token": "", "expires_at": 0.0, "quota_project": ""}


def find_adc_credentials_path() -> Path:
    """依 Google 官方優先順序定位本機 ADC 憑證檔案路徑。"""
    env_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if env_path:
        return Path(env_path)
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", ""))
        return base / "gcloud" / "application_default_credentials.json"
    return Path.home() / ".config" / "gcloud" / "application_default_credentials.json"


def _detect_gcloud_project() -> str:
    """嘗試讀取本機 gcloud CLI 預設專案 ID（未設定則回傳空字串）。"""
    gcloud_bin = shutil.which("gcloud")
    if not gcloud_bin:
        return ""
    try:
        res = subprocess.run(
            [gcloud_bin, "config", "get-value", "project"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        val = (res.stdout or "").strip()
        if res.returncode == 0 and val and val != "(unset)":
            return val
    except Exception:
        pass
    return ""


def inspect_adc_status() -> Dict[str, Any]:
    """檢查本機或行動端注入之 ADC 憑證狀態（不回傳任何機密欄位）。"""
    inline_raw = os.environ.get("TW4D_ADC_JSON", "").strip()
    path = find_adc_credentials_path()
    info: Dict[str, Any] = {
        "exists": bool(inline_raw) or path.exists(),
        "path": "memory://keystore" if inline_raw else str(path),
        "type": "",
        "quota_project_id": "",
        "gcloud_installed": bool(shutil.which("gcloud")),
        "detected_project_id": "",
    }
    if inline_raw or path.exists():
        try:
            data = json.loads(inline_raw) if inline_raw else json.loads(path.read_text(encoding="utf-8"))
            info["type"] = str(data.get("type") or "")
            info["quota_project_id"] = str(data.get("quota_project_id") or "").strip()
        except Exception:
            info["type"] = "invalid_json"

    env_proj = (
        os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
        or os.environ.get("GCLOUD_PROJECT", "").strip()
    )
    info["detected_project_id"] = (
        env_proj or info["quota_project_id"] or _detect_gcloud_project()
    )
    return info


def get_adc_access_token(timeout_sec: int = 15) -> Tuple[str, str]:
    """透過本機 ADC 取得有效的 OAuth2 Access Token，回傳 (access_token, quota_project_id)。"""
    now = time.time()
    if _ADC_TOKEN_CACHE["token"] and now < float(_ADC_TOKEN_CACHE["expires_at"]) - 60:
        return str(_ADC_TOKEN_CACHE["token"]), str(_ADC_TOKEN_CACHE["quota_project"])

    # 1. 若有安裝 google-auth 套件，優先走官方 google.auth.default()
    try:
        import google.auth  # type: ignore
        from google.auth.transport.requests import Request  # type: ignore

        creds, proj = google.auth.default(scopes=[CLOUD_PLATFORM_SCOPE])
        creds.refresh(Request())
        if creds.token:
            exp_ts = creds.expiry.timestamp() if getattr(creds, "expiry", None) else (now + 3000)
            q_proj = str(getattr(creds, "quota_project_id", "") or proj or "").strip()
            _ADC_TOKEN_CACHE.update({"token": creds.token, "expires_at": exp_ts, "quota_project": q_proj})
            return str(creds.token), q_proj
    except ImportError:
        pass
    except Exception:
        # 若 google-auth 失敗則繼續嘗試下方直接換發或 gcloud 備援
        pass

    # 2. 零額外相依：優先檢查行動端記憶體注入 TW4D_ADC_JSON，否則讀取本機 authorized_user ADC JSON 換發 Access Token
    inline_adc_raw = os.environ.get("TW4D_ADC_JSON", "").strip()
    adc_path = find_adc_credentials_path()
    if inline_adc_raw or adc_path.exists():
        try:
            data = json.loads(inline_adc_raw) if inline_adc_raw else json.loads(adc_path.read_text(encoding="utf-8"))
            cred_type = str(data.get("type") or "")
            q_proj = str(data.get("quota_project_id") or "").strip()
            if cred_type == "authorized_user":
                client_id = str(data.get("client_id") or "").strip()
                client_secret = str(data.get("client_secret") or "").strip()
                refresh_token = str(data.get("refresh_token") or "").strip()
                if client_id and client_secret and refresh_token:
                    resp = requests.post(
                        GOOGLE_OAUTH_TOKEN_URL,
                        data={
                            "client_id": client_id,
                            "client_secret": client_secret,
                            "refresh_token": refresh_token,
                            "grant_type": "refresh_token",
                        },
                        timeout=timeout_sec,
                    )
                    if resp.status_code == 200:
                        tok_data = resp.json()
                        access_token = str(tok_data.get("access_token") or "").strip()
                        expires_in = int(tok_data.get("expires_in") or 3600)
                        if access_token:
                            _ADC_TOKEN_CACHE.update(
                                {
                                    "token": access_token,
                                    "expires_at": now + expires_in,
                                    "quota_project": q_proj,
                                }
                            )
                            return access_token, q_proj
                    else:
                        raise RuntimeError(
                            f"ADC OAuth2 換發 Token 失敗（HTTP {resp.status_code}），"
                            "請重新執行 `gcloud auth application-default login` 或 `setup_adc.ps1`"
                        )
            elif cred_type == "service_account":
                raise RuntimeError(
                    "偵測到 Service Account JSON 憑證，請安裝 `pip install google-auth` 以支援私鑰簽章換發 Token。"
                )
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"讀取 ADC 憑證檔失敗（{adc_path}）：{exc}") from exc

    # 3. 備援：透過 gcloud CLI 取得 ADC Access Token
    gcloud_bin = shutil.which("gcloud")
    if gcloud_bin:
        res = subprocess.run(
            [gcloud_bin, "auth", "application-default", "print-access-token"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        tok = (res.stdout or "").strip()
        if res.returncode == 0 and tok:
            _ADC_TOKEN_CACHE.update({"token": tok, "expires_at": now + 1800, "quota_project": ""})
            return tok, ""

    raise RuntimeError(
        "找不到可用的本機 ADC 應用程式預設憑證！請執行截圖中的 "
        '`powershell -c "iex (irm https://storage.googleapis.com/cloud-samples-data/adc/setup_adc.ps1)"` '
        "或 `gcloud auth application-default login` 完成登入。"
    )


def build_vertex_gemini_url(project_id: str, location: str, model: str) -> str:
    loc = (location or "global").strip().lower()
    if loc == "global":
        return VERTEX_GLOBAL_REST_URL.format(project=project_id, model=model)
    return VERTEX_REGIONAL_REST_URL.format(location=loc, project=project_id, model=model)


class AIClient:
    """可切換後端與模型的輕量 AI 呼叫封裝。"""

    def __init__(
        self,
        cfg: Dict[str, Any],
        provider_override: Optional[str] = None,
        model_override: Optional[str] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.logger = logger or logging.getLogger("tw4d.ai")
        ai_cfg = cfg.get("ai") or {}
        self.provider = (provider_override or ai_cfg.get("active_provider") or "gemini").strip().lower()
        self.timeout_sec = int(ai_cfg.get("timeout_sec", 60))
        self.temperature = float(ai_cfg.get("temperature", 0.2))
        self.max_tokens = int(ai_cfg.get("max_tokens", 4096))
        self.export_prompt_file = bool(ai_cfg.get("export_prompt_file", False))
        self.skip_ai_when_no_candidates = bool(ai_cfg.get("skip_ai_when_no_candidates", True))
        self.provider_cfg: Dict[str, Any] = dict(ai_cfg.get(self.provider) or {})

        if model_override is not None and model_override.strip():
            self.model = model_override.strip()
        else:
            self.model = str(self.provider_cfg.get("model") or "").strip()

    @property
    def is_enabled(self) -> bool:
        return self.provider in ("llama_cpp", "ollama", "gemini")

    def describe(self) -> str:
        if not self.is_enabled:
            return "關閉（純規則模式）"
        m = self.model or "(server預設模型)"
        if self.provider == "gemini":
            auth_mode = str(self.provider_cfg.get("auth_mode") or "adc").strip().lower()
            tag = "ADC" if auth_mode == "adc" else "API Key"
            return f"gemini({tag}) / {m}"
        return f"{self.provider} / {m}"

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        export_path: Optional[Path] = None,
    ) -> Tuple[Optional[str], str]:
        """呼叫指定 AI 後端，回傳 (回應文字或 None, 狀態訊息)。"""
        text, _sources, status = self.generate_with_search(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            use_search=False,
            export_path=export_path,
        )
        return text, status

    def generate_with_search(
        self,
        system_prompt: str,
        user_prompt: str,
        use_search: bool = True,
        export_path: Optional[Path] = None,
        min_max_tokens: Optional[int] = None,
    ) -> Tuple[Optional[str], List[Dict[str, str]], str]:
        """呼叫指定 AI 後端（Gemini 支援 Google Search Grounding），回傳 (文字, 來源清單, 狀態)。"""
        if export_path and self.export_prompt_file:
            export_path.parent.mkdir(parents=True, exist_ok=True)
            export_path.write_text(
                f"=== SYSTEM ===\n{system_prompt}\n\n=== USER ===\n{user_prompt}\n",
                encoding="utf-8",
            )

        if not self.is_enabled:
            return None, [], "AI 模式未啟用（純規則模式）"

        orig_max_tokens = self.max_tokens
        if min_max_tokens and min_max_tokens > self.max_tokens:
            self.max_tokens = int(min_max_tokens)

        try:
            sources: List[Dict[str, str]] = []
            search_tag = ""
            if self.provider == "llama_cpp":
                text = self._call_llama_cpp(system_prompt, user_prompt)
                if use_search:
                    search_tag = "・本地無聯網"
            elif self.provider == "ollama":
                text = self._call_ollama(system_prompt, user_prompt)
                if use_search:
                    search_tag = "・本地無聯網"
            elif self.provider == "gemini":
                text, sources, used_web, q_cnt = self._call_gemini_full(
                    system_prompt, user_prompt, use_search=use_search
                )
                if use_search:
                    if used_web:
                        q_txt = f"{q_cnt}次檢索/" if q_cnt else ""
                        search_tag = f"・Google聯網({q_txt}{len(sources)}來源)"
                    else:
                        search_tag = "・未觸發聯網備援"
            else:
                return None, [], f"不支援的 AI provider：{self.provider}"

            if not text or not text.strip():
                return None, sources, f"{self.describe()} 回傳空內容，已降級為純規則摘要"
            return text.strip(), sources, f"OK ({self.describe()}{search_tag})"
        except Exception as exc:
            msg = f"AI 呼叫失敗（{self.describe()}），已優雅降級回純規則模式：{exc}"
            self.logger.warning(msg)
            return None, [], msg
        finally:
            self.max_tokens = orig_max_tokens

    def _call_llama_cpp(self, system_prompt: str, user_prompt: str) -> str:
        base_url = str(self.provider_cfg.get("base_url") or "http://127.0.0.1:8080/v1").rstrip("/")
        api_key = str(self.provider_cfg.get("api_key") or "sk-local")
        url = f"{base_url}/chat/completions"

        payload: Dict[str, Any] = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if self.model:
            payload["model"] = self.model

        resp = requests.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=self.timeout_sec,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"llama.cpp HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        choices = data.get("choices") or []
        return str((choices[0].get("message") or {}).get("content") or "") if choices else ""

    def _call_ollama(self, system_prompt: str, user_prompt: str) -> str:
        base_url = str(self.provider_cfg.get("base_url") or "http://127.0.0.1:11434").rstrip("/")
        model = self.model or "qwen2.5:14b"
        url = f"{base_url}/api/chat"

        payload = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {
                "temperature": self.temperature,
                "num_predict": self.max_tokens,
            },
        }
        resp = requests.post(url, json=payload, timeout=self.timeout_sec)
        if resp.status_code != 200:
            raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        return str((data.get("message") or {}).get("content") or "")

    def _call_gemini(self, system_prompt: str, user_prompt: str) -> str:
        text, _, _, _ = self._call_gemini_full(system_prompt, user_prompt, use_search=False)
        return text

    def _call_gemini_full(
        self, system_prompt: str, user_prompt: str, use_search: bool = False
    ) -> Tuple[str, List[Dict[str, str]], bool, int]:
        auth_mode = str(self.provider_cfg.get("auth_mode") or "adc").strip().lower()
        if auth_mode == "api_key":
            return self._call_gemini_api_key_full(system_prompt, user_prompt, use_search=use_search)
        return self._call_gemini_vertex_adc_full(system_prompt, user_prompt, use_search=use_search)

    def _call_gemini_vertex_adc(self, system_prompt: str, user_prompt: str) -> str:
        text, _, _, _ = self._call_gemini_vertex_adc_full(system_prompt, user_prompt, use_search=False)
        return text

    def _call_gemini_vertex_adc_full(
        self, system_prompt: str, user_prompt: str, use_search: bool = False
    ) -> Tuple[str, List[Dict[str, str]], bool, int]:
        """透過本機 ADC（應用程式預設憑證）呼叫 Vertex AI Gemini REST API（可選開啟 Google Search Grounding）。"""
        access_token, adc_quota_proj = get_adc_access_token(timeout_sec=min(20, self.timeout_sec))
        project_id = (
            str(self.provider_cfg.get("project_id") or "").strip()
            or os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
            or os.environ.get("GCLOUD_PROJECT", "").strip()
            or adc_quota_proj
            or _detect_gcloud_project()
        )
        if not project_id:
            raise RuntimeError(
                "已取得本機 ADC 憑證，但尚未設定 Google Cloud 專案 ID（project_id）！"
                "請在「AI 與系統設定」填入您的 GCP 專案 ID，或執行 "
                "`gcloud auth application-default set-quota-project <您的專案ID>`。"
            )

        location = str(self.provider_cfg.get("location") or "global").strip() or "global"
        model = self.model or "gemini-2.5-flash"
        url = build_vertex_gemini_url(project_id=project_id, location=location, model=model)

        gen_cfg: Dict[str, Any] = {
            "temperature": self.temperature,
            "maxOutputTokens": self.max_tokens,
        }
        thinking_level = str(self.provider_cfg.get("thinking_level") or "low").strip().lower()
        model_low = model.lower()
        if thinking_level in ("low", "medium", "high") and (
            "gemini-4" in model_low or "gemini-3" in model_low
        ):
            gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level.upper()}

        payload: Dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        used_web = False
        if use_search:
            payload["tools"] = [{"googleSearch": {}}]
            used_web = True

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "x-goog-user-project": project_id,
        }
        req_timeout = max(self.timeout_sec, 240) if use_search else max(self.timeout_sec, 90)
        resp = requests.post(url, json=payload, headers=headers, timeout=req_timeout)

        # 若 Token 剛好過期，清空快取重試一次
        if resp.status_code == 401:
            _ADC_TOKEN_CACHE["token"] = ""
            _ADC_TOKEN_CACHE["expires_at"] = 0.0
            access_token, _ = get_adc_access_token(timeout_sec=min(20, self.timeout_sec))
            headers["Authorization"] = f"Bearer {access_token}"
            resp = requests.post(url, json=payload, headers=headers, timeout=req_timeout)

        # 若特定模型不支援 thinkingConfig 欄位，自動移除後重試一次確保相容
        if resp.status_code == 400 and "thinkingConfig" in gen_cfg and "thinking" in resp.text.lower():
            gen_cfg.pop("thinkingConfig", None)
            resp = requests.post(url, json=payload, headers=headers, timeout=req_timeout)

        # 若特定模型／專案不支援 googleSearch 工具，優雅降級為無聯網模式重試一次
        if resp.status_code == 400 and "tools" in payload:
            self.logger.warning("Vertex AI 模型不支援 googleSearch 工具，降級為無聯網分析：%s", resp.text[:180])
            payload.pop("tools", None)
            used_web = False
            resp = requests.post(url, json=payload, headers=headers, timeout=req_timeout)

        if resp.status_code == 429:
            raise RuntimeError("Vertex AI Gemini 已達速率／配額上限 (HTTP 429)")
        if resp.status_code == 403:
            raise RuntimeError(
                f"Vertex AI 權限或 API 未啟用 (HTTP 403)：請確認已在專案 `{project_id}` 啟用 Vertex AI API "
                f"並綁定帳單帳戶。原始訊息：{resp.text[:240]}"
            )
        if resp.status_code != 200:
            raise RuntimeError(f"Vertex AI Gemini HTTP {resp.status_code}: {resp.text[:260]}")

        data = resp.json()
        srcs, q_cnt = self._extract_grounding_info(data)
        return self._extract_gemini_text(data), srcs, used_web, q_cnt

    @staticmethod
    def _extract_grounding_sources(data: Dict[str, Any]) -> List[Dict[str, str]]:
        """相容舊介面：回傳真實檢索來源清單。"""
        srcs, _ = AIClient._extract_grounding_info(data)
        return srcs

    @staticmethod
    def _extract_grounding_info(data: Dict[str, Any]) -> Tuple[List[Dict[str, str]], int]:
        """從 Gemini groundingMetadata 擷取真實檢索來源與搜尋次數（支援 Vertex AI / AI Studio 雙格式）。"""
        candidates = data.get("candidates") or []
        if not candidates:
            return [], 0
        cand = candidates[0]
        gm = cand.get("groundingMetadata") or cand.get("grounding_metadata") or {}
        queries = gm.get("webSearchQueries") or gm.get("web_search_queries") or []
        chunks = gm.get("groundingChunks") or gm.get("grounding_chunks") or []
        seen: set[str] = set()
        out: List[Dict[str, str]] = []
        for ch in chunks:
            web = ch.get("web") or ch.get("retrievedContext") or {}
            uri = str(web.get("uri") or web.get("url") or "").strip()
            title = str(web.get("title") or web.get("domain") or "").strip()
            if not uri or uri in seen:
                continue
            seen.add(uri)
            out.append({"title": title or uri[:60], "uri": uri})
        return out, len(queries)

    @staticmethod
    def _extract_gemini_text(data: Dict[str, Any]) -> str:
        """從 Gemini 回應擷取最終正文（過濾內部 thought 區塊，遇 MAX_TOKENS 提供明確診斷）。"""
        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        cand = candidates[0]
        parts = ((cand.get("content") or {}).get("parts")) or []
        # 優先取非思考過程（thought != True）的最終回答文字
        answer_texts = [
            str(p.get("text") or "")
            for p in parts
            if p.get("text") and not p.get("thought")
        ]
        joined = "\n".join(answer_texts).strip()
        if joined:
            return joined

        finish_reason = str(cand.get("finishReason") or "")
        usage = data.get("usageMetadata") or {}
        thoughts_tok = usage.get("thoughtsTokenCount")
        if finish_reason == "MAX_TOKENS":
            extra = f"（思考耗用 {thoughts_tok} tokens）" if thoughts_tok else ""
            raise RuntimeError(
                f"模型達到 maxOutputTokens 上限未能輸出正文{extra}，建議調高 max_tokens 或將思考等級設為 low"
            )
        if finish_reason and finish_reason != "STOP":
            raise RuntimeError(f"模型未回傳正文（finishReason={finish_reason}）")
        return ""

    def _call_gemini_api_key(self, system_prompt: str, user_prompt: str) -> str:
        text, _, _, _ = self._call_gemini_api_key_full(system_prompt, user_prompt, use_search=False)
        return text

    def _call_gemini_api_key_full(
        self, system_prompt: str, user_prompt: str, use_search: bool = False
    ) -> Tuple[str, List[Dict[str, str]], bool, int]:
        """舊版備援：以 API Key 呼叫 AI Studio Gemini API（支援 Google Search Grounding）。"""
        api_key = str(self.provider_cfg.get("api_key") or "").strip()
        if not api_key:
            raise RuntimeError("尚未設定 Gemini API Key（若組織禁止 API Key 請改用 ADC 模式）")

        model = self.model or "gemini-2.5-flash"
        url = GEMINI_API_KEY_REST_URL.format(model=model)
        payload: Dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": self.max_tokens,
            },
        }
        used_web = False
        if use_search:
            payload["tools"] = [{"google_search": {}}]
            used_web = True

        req_timeout = max(self.timeout_sec, 240) if use_search else max(self.timeout_sec, 90)
        resp = requests.post(
            url,
            json=payload,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            timeout=req_timeout,
        )
        if resp.status_code == 400 and "tools" in payload:
            payload.pop("tools", None)
            used_web = False
            resp = requests.post(
                url,
                json=payload,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                timeout=req_timeout,
            )
        if resp.status_code == 429:
            raise RuntimeError("Gemini API 已達免費／速率上限 (HTTP 429)")
        if resp.status_code != 200:
            raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:240]}")

        data = resp.json()
        srcs, q_cnt = self._extract_grounding_info(data)
        return self._extract_gemini_text(data), srcs, used_web, q_cnt
