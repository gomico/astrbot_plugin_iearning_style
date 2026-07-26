from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

from astrbot.api import logger
from astrbot.api.web import error_response, json_response, request


PLUGIN_NAME = "astrbot_plugin_iearning_style"
PAGE_API_PREFIX = f"/{PLUGIN_NAME}/page"
KINDS = {"universal", "contextual", "specific"}


class LearningPageApi:
    def __init__(self, data_manager):
        self.data_manager = data_manager

    def register_routes(self, context) -> None:
        context.register_web_api(
            f"{PAGE_API_PREFIX}/learned", self.list_items, ["GET"], "List learned styles"
        )
        context.register_web_api(
            f"{PAGE_API_PREFIX}/learned/update",
            self.update_item,
            ["POST"],
            "Update learned style",
        )
        context.register_web_api(
            f"{PAGE_API_PREFIX}/learned/delete",
            self.delete_item,
            ["POST"],
            "Delete learned style",
        )
        context.register_web_api(
            f"{PAGE_API_PREFIX}/learned/delete-batch",
            self.delete_items,
            ["POST"],
            "Delete learned styles",
        )
        context.register_web_api(
            f"{PAGE_API_PREFIX}/learned/add",
            self.add_item,
            ["POST"],
            "Add learned style",
        )

    @staticmethod
    def _store(data_manager, kind: str) -> dict[str, list[dict[str, Any]]] | None:
        return getattr(data_manager, kind, None) if kind in KINDS else None

    def _items(self) -> list[dict[str, Any]]:
        result = []
        for kind in KINDS:
            store = self._store(self.data_manager, kind) or {}
            for session_id, items in store.items():
                for index, item in enumerate(items):
                    result.append(
                        {
                            **deepcopy(item),
                            "session_id": session_id,
                            "kind": kind,
                            "index": index,
                            "approved": item.get("approved", True),
                        }
                    )
        return result

    async def list_items(self):
        return json_response({"items": self._items()})

    @staticmethod
    def _location(body: dict[str, Any]):
        session_id = str(body.get("session_id", "")).strip()
        kind = str(body.get("kind", "")).strip()
        try:
            index = int(body.get("index", -1))
        except (TypeError, ValueError):
            index = -1
        if not session_id or kind not in KINDS or index < 0:
            return None
        return session_id, kind, index

    async def update_item(self):
        body = await request.json(default={})
        location = self._location(body)
        if not location:
            return error_response("参数无效", status_code=400)
        session_id, kind, index = location
        store = self._store(self.data_manager, kind)
        items = store.get(session_id, []) if store is not None else []
        if index >= len(items):
            return error_response("条目不存在", status_code=404)

        item = items[index]
        if "approved" in body:
            if not isinstance(body["approved"], bool):
                return error_response("approved 必须是布尔值", status_code=400)
            item["approved"] = body["approved"]
        if kind in {"universal", "specific"} and "content" in body:
            content = str(body["content"]).strip()
            if not content:
                return error_response("内容不能为空", status_code=400)
            item["content"] = content
        if kind == "contextual":
            for field in ("scene", "behavior"):
                if field in body:
                    value = str(body[field]).strip()
                    if not value:
                        return error_response(f"{field} 不能为空", status_code=400)
                    item[field] = value
        if kind == "specific" and "trigger_regex" in body:
            trigger_regex = str(body["trigger_regex"]).strip()
            try:
                re.compile(trigger_regex)
            except re.error as exc:
                return error_response(f"触发正则无效: {exc}", status_code=400)
            item["trigger_regex"] = trigger_regex

        self._mark_dirty(kind)
        await self.data_manager.force_save()
        return json_response({"success": True})

    async def delete_item(self):
        body = await request.json(default={})
        location = self._location(body)
        if not location:
            return error_response("参数无效", status_code=400)
        session_id, kind, index = location
        store = self._store(self.data_manager, kind)
        items = store.get(session_id, []) if store is not None else []
        if index >= len(items):
            return error_response("条目不存在", status_code=404)
        items.pop(index)
        if not items:
            store.pop(session_id, None)
        self._mark_dirty(kind)
        await self.data_manager.force_save()
        return json_response({"success": True})

    async def delete_items(self):
        body = await request.json(default={})
        locations = body.get("items", [])
        logger.debug("学习管理批量删除请求: %s", locations)
        if not isinstance(locations, list) or not locations:
            return error_response("参数无效", status_code=400)

        grouped: dict[tuple[str, str], list[int]] = {}
        for item in locations:
            if not isinstance(item, dict):
                return error_response("参数无效", status_code=400)
            location = self._location(item)
            if not location:
                return error_response("参数无效", status_code=400)
            session_id, kind, index = location
            grouped.setdefault((session_id, kind), []).append(index)

        for (session_id, kind), indexes in grouped.items():
            store = self._store(self.data_manager, kind)
            items = store.get(session_id, []) if store is not None else []
            if len(set(indexes)) != len(indexes) or any(index >= len(items) for index in indexes):
                return error_response("条目不存在", status_code=404)
            for index in sorted(indexes, reverse=True):
                items.pop(index)
            if not items:
                store.pop(session_id, None)
            self._mark_dirty(kind)

        await self.data_manager.force_save()
        logger.debug("学习管理批量删除完成: %d 条", len(locations))
        return json_response({"success": True})

    async def add_item(self):
        body = await request.json(default={})
        session_id = str(body.get("session_id", "")).strip()
        kind = str(body.get("kind", "")).strip()
        if not session_id or kind not in KINDS:
            return error_response("参数无效", status_code=400)

        if kind == "contextual":
            scene = str(body.get("scene", "")).strip()
            behavior = str(body.get("behavior", "")).strip()
            if not scene or not behavior:
                return error_response("场景和行为不能为空", status_code=400)
            item = {"scene": scene, "behavior": behavior, "approved": True}
        else:
            content = str(body.get("content", "")).strip()
            if not content:
                return error_response("内容不能为空", status_code=400)
            item = {"content": content, "approved": True}
            if kind == "specific":
                trigger_regex = str(body.get("trigger_regex", "")).strip()
                try:
                    re.compile(trigger_regex)
                except re.error as exc:
                    return error_response(f"触发正则无效: {exc}", status_code=400)
                item["trigger_regex"] = trigger_regex
                item["trigger_count"] = 0

        store = self._store(self.data_manager, kind)
        store.setdefault(session_id, []).append(item)
        self._mark_dirty(kind)
        await self.data_manager.force_save()
        return json_response({"success": True})

    def _mark_dirty(self, kind: str) -> None:
        setattr(self.data_manager, f"_dirty_{kind}", True)
