import json
import logging
import math
import re
from collections import Counter
from typing import Any

logger = logging.getLogger(__name__)


class SmartSelector:
    """召回少量相关风格/黑话，再交给轻量 LLM 精排。"""

    def __init__(self, data_manager, context, config: dict[str, Any]):
        self.data_manager = data_manager
        self.context = context
        self.config = config

    def _items(self, session_id: str) -> list[dict[str, Any]]:
        items = []
        for item in self.data_manager.get_universal_for_session(session_id):
            if item.get("approved", True):
                items.append({**item, "kind": "style", "level": "universal"})
        for item in self.data_manager.get_contextual_for_session(session_id):
            if item.get("approved", True):
                items.append({**item, "kind": "style", "level": "contextual"})
        for item in self.data_manager.get_specific_for_session(session_id):
            if item.get("approved", True):
                items.append({**item, "kind": "jargon", "level": "specific"})
        return items

    @staticmethod
    def item_key(item: dict[str, Any]) -> str:
        return "|".join(
            str(item.get(key, ""))
            for key in ("level", "content", "scene", "behavior", "trigger_regex")
        )

    @staticmethod
    def _text(item: dict[str, Any]) -> str:
        return " ".join(
            str(item.get(key, ""))
            for key in ("content", "scene", "behavior", "trigger_regex")
            if item.get(key)
        ).strip()

    @staticmethod
    def _tokens(text: str) -> list[str]:
        words = re.findall(r"[\w]+|[^\s\w]", text.lower(), re.UNICODE)
        return [word for word in words if word.strip()]

    def retrieve(self, session_id: str, message: str) -> list[dict[str, Any]]:
        items = self._items(session_id)
        if not items or not message.strip():
            return []

        query_tokens = Counter(self._tokens(message))
        scored = []
        for index, item in enumerate(items):
            text = self._text(item)
            tokens = Counter(self._tokens(text))
            overlap = sum(min(query_tokens[token], count) for token, count in tokens.items())
            exact = 0
            trigger = str(item.get("trigger_regex", ""))
            if item["kind"] == "jargon" and trigger:
                try:
                    exact = 5 if re.search(trigger, message, re.IGNORECASE) else 0
                except re.error:
                    exact = 0
            score = exact + overlap / max(1, math.log2(len(tokens) + 2))
            if item["level"] == "universal":
                score += 0.05
            scored.append((score, item.get("trigger_count", 0), index, item))

        scored.sort(key=lambda row: (row[0], row[1], -row[2]), reverse=True)
        limit = max(1, int(self.config.get("retrieval_candidate_limit", 20)))
        return [item for score, _, _, item in scored[:limit] if score > 0] or [
            item for _, _, _, item in scored[:limit]
        ]

    async def select(
        self,
        session_id: str,
        message: str,
        excluded_keys: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        candidates = self.retrieve(session_id, message)
        if excluded_keys:
            candidates = [
                item for item in candidates if self.item_key(item) not in excluded_keys
            ]
        if not candidates:
            return [], "none"

        max_items = max(0, int(self.config.get("max_injected_items", 5)))
        if not self.config.get("enable_rerank", True) or len(candidates) <= max_items:
            return candidates[:max_items], "retrieval"

        selected = await self._rerank(message, candidates, max_items)
        if selected:
            by_id = {str(item.get("_selector_id", i)): item for i, item in enumerate(candidates)}
            return [by_id[item_id] for item_id in selected if item_id in by_id], "rerank"
        return candidates[:max_items], "fallback"

    async def _rerank(
        self, message: str, candidates: list[dict[str, Any]], max_items: int
    ) -> list[str]:
        provider_id = self.config.get("rerank_provider_id", "")
        provider = self.context.get_provider_by_id(provider_id) if provider_id else None
        if provider is None:
            if provider_id:
                logger.warning(
                    f"配置的精排提供商 ID '{provider_id}' 未找到，回退到默认对话模型。"
                )
            provider = self.context.get_using_provider()
        if provider is None:
            return []

        payload = []
        for index, item in enumerate(candidates):
            item["_selector_id"] = str(index)
            payload.append(
                {
                    "id": str(index),
                    "kind": item["kind"],
                    "text": self._text(item),
                }
            )
        prompt = (
            "从候选的群聊表达风格和黑话中，选择最适合当前消息的项目。"
            f"最多选择 {max_items} 个；不适合可以返回空列表。只返回 JSON："
            '{"selected_ids":["0"]}\n'
            f"当前消息：{message}\n候选：{json.dumps(payload, ensure_ascii=False)}"
        )
        try:
            response = await provider.text_chat(
                prompt=prompt,
                contexts=[],
                system_prompt="你是一个严格的群聊风格检索器，不要改写候选内容。",
            )
            raw = response.completion_text if response.role == "assistant" else ""
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            result = json.loads(match.group(0)) if match else {}
            valid = {str(index) for index in range(len(candidates))}
            return list(
                dict.fromkeys(
                    str(value)
                    for value in result.get("selected_ids", [])
                    if str(value) in valid
                )
            )[:max_items]
        except Exception as exc:
            logger.warning(f"风格/黑话精排失败，回退召回结果: {exc}")
            return []

    def render(self, items: list[dict[str, Any]]) -> str:
        styles = []
        jargons = []
        for item in items:
            if item["kind"] == "jargon":
                content = item.get("content", "")
                trigger = item.get("trigger_regex", "")
                jargons.append(f"{content}（触发：{trigger}）" if trigger else str(content))
            elif item.get("level") == "contextual":
                styles.append(f"{item.get('scene', '')}→{item.get('behavior', '')}")
            else:
                styles.append(str(item.get("content", "")))

        sections = []
        if styles:
            sections.append("表达方式参考：" + "；".join(styles))
        if jargons:
            sections.append("群聊黑话参考：" + "；".join(jargons))
        text = "\n".join(sections)
        limit = max(200, int(self.config.get("max_injected_chars", 1800)))
        return text[:limit]
