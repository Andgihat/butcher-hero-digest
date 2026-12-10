"""AI summarization with Gemini, OpenRouter, OpenAI-compatible, and Demo fallback."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import httpx

from src.config import AppConfig
from src.models import DigestCard, RawItem


class QuotaExceededError(RuntimeError):
    """Raised when the configured AI provider quota/rate limit is exhausted."""


SYSTEM_PROMPT = """Ты — аналитик игровых медиа и комьюнити для команды Multicast Games (игра Butcher Hero).
Тебе передаётся кластер сторонних публикаций и обсуждений на одну тему.
Сформируй строгий JSON на русском языке со следующими полями:
- headline: краткий информативный заголовок на русском (до 110 символов)
- summary: выжимка на русском. Для статьи/ролика — главное содержание. Для Reddit/X — суть спора, аргументы сторон и что нового появилось в ветке.
- author_addition: если сторонний автор разбирает официальный патч/анонс студии, кратко опиши, что именно он добавил (тесты, критика, новые наблюдения), иначе "".
- facts: список (list[str]) подтверждённых фактов.
- opinions_and_bugs: список (list[str]) мнений игроков и сообщений об ошибках (отдельно от фактов).
- is_title_only: boolean (true, если доступен только заголовок без текста/транскрипта).
- image_url: выбери один наиболее подходящий URL картинки из переданных image_urls (если картинка уместна к теме карточки) или "" если подходящих нет или список пуст.

Отвечай ТОЛЬКО валидным JSON без markdown-обёрток."""


def _build_cluster_payload(cluster: list[RawItem]) -> str:
    parts: list[dict[str, Any]] = []
    for item in cluster:
        parts.append(
            {
                "platform": item.platform,
                "item_type": item.item_type,
                "title": item.title,
                "author": item.author,
                "url": item.url,
                "published_at": item.published_at,
                "discusses_official_patch": item.discusses_official,
                "is_title_only": item.is_title_only,
                "content": item.content,
                "image_urls": item.image_urls[:3],
                "comments": [
                    {"author": c.author, "text": c.text, "url": c.url}
                    for c in item.comments[:6]
                ],
            }
        )
    return json.dumps(parts, ensure_ascii=False, indent=2)


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    return json.loads(cleaned.strip())


def _card_id(cluster: list[RawItem], digest_date: str) -> str:
    keys = sorted(i.canonical_url or i.external_id for i in cluster)
    raw = f"{digest_date}|{'|'.join(keys)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class Summarizer:
    """Summarizes clustered RawItems into DigestCard objects."""

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def summarize_cluster(self, cluster: list[RawItem], digest_date: str) -> DigestCard:
        provider = self._effective_provider()
        if provider == "demo":
            data = self._summarize_demo(cluster)
        elif provider == "gemini":
            data = self._call_gemini(cluster)
        elif provider == "openrouter":
            try:
                data = self._call_openai_style(
                    url="https://openrouter.ai/api/v1/chat/completions",
                    api_key=self.cfg.openrouter_api_key,
                    model=self.cfg.openrouter_model,
                    cluster=cluster,
                )
            except QuotaExceededError:
                if self.cfg.openrouter_model == "openrouter/free":
                    raise
                data = self._call_openai_style(
                    url="https://openrouter.ai/api/v1/chat/completions",
                    api_key=self.cfg.openrouter_api_key,
                    model="openrouter/free",
                    cluster=cluster,
                )
        elif provider == "openai_compatible":
            base = self.cfg.llm_base_url.rstrip("/")
            data = self._call_openai_style(
                url=f"{base}/chat/completions",
                api_key=self.cfg.llm_api_key,
                model=self.cfg.llm_model,
                cluster=cluster,
            )
        else:
            data = self._summarize_demo(cluster)

        links: list[dict[str, str]] = []
        seen_links: set[str] = set()
        for item in cluster:
            if item.url and item.url not in seen_links:
                seen_links.add(item.url)
                links.append(
                    {
                        "label": f"{item.platform.upper()} · {item.author}",
                        "url": item.url,
                    }
                )
            for c in item.comments[:2]:
                if c.url and c.url not in seen_links:
                    seen_links.add(c.url)
                    links.append({"label": f"Комментарий {c.author}", "url": c.url})

        rep = cluster[0]
        all_title_only = all(i.is_title_only for i in cluster)
        is_thread_update = any(bool(i.raw_meta.get("is_thread_update")) for i in cluster)

        raw_addition = data.get("author_addition") or ""
        if isinstance(raw_addition, list):
            raw_addition = "; ".join(str(x) for x in raw_addition)
        elif not isinstance(raw_addition, str):
            raw_addition = str(raw_addition)
        discusses_official = any(i.discusses_official for i in cluster)
        modes = {i.source_mode for i in cluster}
        if modes == {"saved"}:
            source_mode = "saved"
        elif modes == {"live"}:
            source_mode = "live"
        else:
            source_mode = "mixed"

        candidate_images = {
            img for item in cluster for img in item.image_urls if img.startswith(("http://", "https://"))
        }
        chosen_image = str(data.get("image_url") or "").strip()
        if chosen_image not in candidate_images:
            chosen_image = ""

        return DigestCard(
            card_id=_card_id(cluster, digest_date),
            digest_date=digest_date,
            headline=str(data.get("headline") or rep.title),
            item_type=rep.item_type,
            platforms=sorted({i.platform for i in cluster}),
            authors=list(dict.fromkeys(i.author for i in cluster)),
            published_at=max(i.published_at for i in cluster),
            summary=str(data.get("summary") or rep.content or rep.title),
            facts=[str(x) for x in (data.get("facts") or [])],
            opinions_and_bugs=[str(x) for x in (data.get("opinions_and_bugs") or [])],
            author_addition=raw_addition if discusses_official else "",
            discusses_official=discusses_official,
            is_title_only=bool(data.get("is_title_only", all_title_only)),
            is_thread_update=is_thread_update,
            links=links,
            topic_key=rep.topic_hint or rep.canonical_url,
            source_mode=source_mode,
            image_url=chosen_image,
        )

    def _effective_provider(self) -> str:
        p = self.cfg.ai_provider
        if p == "gemini" and self.cfg.gemini_api_key:
            return "gemini"
        if p == "openrouter" and self.cfg.openrouter_api_key:
            return "openrouter"
        if p == "openai_compatible" and self.cfg.llm_base_url:
            return "openai_compatible"
        return "demo"

    def _post_json_with_retry(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        resp = None
        for attempt in range(2):
            try:
                resp = httpx.post(
                    url,
                    headers=headers or {},
                    params=params or {},
                    json=payload,
                    timeout=30.0,
                )
                break
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt == 1:
                    raise
                time.sleep(1.0)
        if resp is None:
            raise RuntimeError("Не удалось получить ответ от ИИ-провайдера.")
        low_text = resp.text.lower()
        if resp.status_code == 429 or (
            resp.status_code >= 400 and ("resource_exhausted" in low_text or "quota" in low_text)
        ):
            raise QuotaExceededError(f"Квота ИИ-провайдера исчерпана (HTTP {resp.status_code}).")
        resp.raise_for_status()
        return resp.json()

    def _call_gemini(self, cluster: list[RawItem]) -> dict[str, Any]:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.cfg.gemini_model}:generateContent"
        )
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": _build_cluster_payload(cluster)}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
        }
        body = self._post_json_with_retry(url, payload, params={"key": self.cfg.gemini_api_key})
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        return _extract_json(text)

    def _call_openai_style(
        self, url: str, api_key: str, model: str, cluster: list[RawItem]
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _build_cluster_payload(cluster)},
            ],
            "temperature": 0.2,
        }
        body = self._post_json_with_retry(url, payload, headers=headers)
        text = body["choices"][0]["message"]["content"]
        return _extract_json(text)

    def _summarize_demo(self, cluster: list[RawItem]) -> dict[str, Any]:
        """Deterministic offline summary for demo mode without API keys."""
        rep = cluster[0]
        first_img = next((img for i in cluster for img in i.image_urls if img.startswith("http")), "")
        if all(i.is_title_only for i in cluster):
            return {
                "headline": rep.title,
                "summary": (
                    f"Доступен только заголовок публикации от {rep.author}. "
                    "Полный текст материала не удалось получить автоматически — откройте первоисточник."
                ),
                "author_addition": "",
                "facts": ["Опубликован материал с заголовком: «" + rep.title + "»."],
                "opinions_and_bugs": [],
                "is_title_only": True,
                "image_url": first_img,
            }

        joined_text = " ".join(
            f"{i.title} {i.content} {' '.join(c.text for c in i.comments)}"
            for i in cluster
        ).lower()

        if any(i.discusses_official for i in cluster) and "0.8.4" in joined_text:
            return {
                "headline": "Разбор патча 0.8.4: тесты Vampire's Sanctum и баг Soul Graph",
                "summary": (
                    "Независимый автор HookMaster Plays протестировал изменения официального патча 0.8.4 "
                    "на практике и сравнил заявленные правки с поведением игры."
                ),
                "author_addition": (
                    "Автор подтвердил снижение ХП элитников на 15%, но обнаружил, что 4-й узел "
                    "Soul Graph всё ещё сбрасывает бонус скорости атаки после телепорта, и порекомендовал "
                    "амулет Кровавого Крюка."
                ),
                "facts": [
                    "ХП элитных мобов в Vampire's Sanctum действительно снижено на 15%.",
                ],
                "opinions_and_bugs": [
                    "Сообщение о баге: 4-й узел Soul Graph сбрасывает бонус скорости атаки после телепорта на остров.",
                    "Рекомендация автора: использовать амулет Кровавого Крюка для фарма.",
                ],
                "is_title_only": False,
                "image_url": first_img,
            }

        if "shroomvale" in joined_text and "adaptive gluttony" in joined_text:
            return {
                "headline": "Спор о сложности Shroomvale 40+ и потолке Adaptive Gluttony",
                "summary": (
                    "На Reddit и в X игроки спорят, почему после 40-й волны в Shroomvale падает эффективность "
                    "сборки через Adaptive Gluttony. В свежих комментариях участники проверили формулу "
                    "и предложили альтернативный крит-билд."
                ),
                "author_addition": "",
                "facts": [
                    "Обсуждение ведётся одновременно на Reddit и в X.",
                ],
                "opinions_and_bugs": [
                    "Наблюдение игроков: стаки Adaptive Gluttony перестают перемножаться с критом после 500 поглощений (возможный скрытый софткап).",
                    "Мнение сообщества: топор из Candyland в крит-билде закрывает босса примерно в 2 раза быстрее.",
                ],
                "is_title_only": False,
                "image_url": first_img,
            }

        comment_snippets = [c.text for i in cluster for c in i.comments[:3] if c.text]
        summary_body = rep.content[:320] if rep.content else rep.title
        if comment_snippets:
            summary_body += f" Новые комментарии: {comment_snippets[0][:180]}"

        return {
            "headline": rep.title,
            "summary": summary_body,
            "author_addition": rep.content[:220] if any(i.discusses_official for i in cluster) else "",
            "facts": [f"Материал опубликован на {rep.platform} ({rep.author})."],
            "opinions_and_bugs": comment_snippets[:2],
            "is_title_only": rep.is_title_only,
            "image_url": first_img,
        }
