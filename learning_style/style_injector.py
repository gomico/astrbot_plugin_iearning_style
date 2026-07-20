from typing import Any

from astrbot.api import logger

from .smart_selector import SmartSelector


class StyleInjector:
    """
    只注入与当前消息相关的少量表达方式和群聊黑话。
    """

    def __init__(self, data_manager, config: dict[str, Any]):
        self.data_manager = data_manager
        self.config = config
        self.smart_selector = None
        self._busy = False

    def set_context(self, context):
        self.smart_selector = SmartSelector(self.data_manager, context, self.config)

    @property
    def busy(self) -> bool:
        return self._busy

    def should_inject_style(self, session_id: str) -> bool:
        if not self.config.get("enable_style_injection", True):
            return False

        universal = self.data_manager.get_universal_for_session(session_id)
        contextual = self.data_manager.get_contextual_for_session(session_id)
        specific = self.data_manager.get_specific_for_session(session_id)
        return bool(universal) or bool(contextual) or bool(specific)

    async def inject_style_to_prompt(
        self, session_id: str, original_system_prompt: str, message: str = ""
    ) -> str:
        if not self.should_inject_style(session_id):
            return original_system_prompt

        try:
            if not self.smart_selector:
                return original_system_prompt
            self._busy = True
            items, source = await self.smart_selector.select(session_id, message)
            style_text = self.smart_selector.render(items)
            if not style_text:
                return original_system_prompt

            full_style_text = f"在回复时，仅在合适时参考以下群聊信息：\n{style_text}"

            if not original_system_prompt.strip():
                return full_style_text

            new_prompt = f"{original_system_prompt}\n\n{full_style_text}"
            logger.debug(f"为会话 {session_id} 注入 {len(items)} 条群聊信息（{source}）")
            return new_prompt

        except Exception as e:
            logger.error(f"注入风格时发生错误: {e}")
            return original_system_prompt
        finally:
            self._busy = False

    def get_style_summary(self, session_id: str) -> dict[str, Any]:
        universal = self.data_manager.get_universal_for_session(session_id)
        contextual = self.data_manager.get_contextual_for_session(session_id)
        specific = self.data_manager.get_specific_for_session(session_id)

        total = len(universal) + len(contextual) + len(specific)

        if total == 0:
            return {
                "has_styles": False,
                "total_styles": 0,
                "universal_count": 0,
                "contextual_count": 0,
                "specific_count": 0,
                "universal_preview": [],
                "contextual_preview": [],
                "specific_preview": [],
            }

        universal_preview = [t["content"] for t in universal[:3]]
        contextual_preview = [
            f"{t['scene']}→{t['behavior']}" for t in contextual[:3]
        ]
        specific_sorted = sorted(
            specific, key=lambda t: t.get("trigger_count", 0), reverse=True
        )
        specific_preview = [t["content"] for t in specific_sorted[:3]]

        return {
            "has_styles": True,
            "total_styles": total,
            "universal_count": len(universal),
            "contextual_count": len(contextual),
            "specific_count": len(specific),
            "universal_preview": universal_preview,
            "contextual_preview": contextual_preview,
            "specific_preview": specific_preview,
        }
