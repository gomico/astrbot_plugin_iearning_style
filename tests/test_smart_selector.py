import asyncio
import unittest

from learning_style.smart_selector import SmartSelector


class FakeDataManager:
    def get_universal_for_session(self, _session_id):
        return [{"content": "喜欢短句和颜文字，好耶时用短句"}]

    def get_contextual_for_session(self, _session_id):
        return [{"scene": "被夸奖", "behavior": "先否认再开玩笑"}]

    def get_specific_for_session(self, _session_id):
        return [
            {"content": "好耶（表示开心）", "trigger_regex": "好耶", "trigger_count": 3},
            {"content": "无关黑话", "trigger_regex": "不存在", "trigger_count": 1},
        ]


class FakeResponse:
    role = "assistant"
    completion_text = '{"selected_ids":["1", "0", "999"]}'


class FakeProvider:
    async def text_chat(self, **_kwargs):
        return FakeResponse()


class FakeContext:
    def get_using_provider(self):
        return FakeProvider()

    def get_provider_by_id(self, _provider_id):
        return FakeProvider()


class SmartSelectorTest(unittest.TestCase):
    def test_exact_jargon_is_retrieved(self):
        selector = SmartSelector(FakeDataManager(), FakeContext(), {"retrieval_candidate_limit": 2})
        items = selector.retrieve("chat", "好耶！")
        self.assertEqual(items[0]["kind"], "jargon")

    def test_rerank_filters_unknown_ids(self):
        selector = SmartSelector(
            FakeDataManager(),
            FakeContext(),
            {"retrieval_candidate_limit": 4, "max_injected_items": 1},
        )
        items, source = asyncio.run(selector.select("chat", "好耶！"))
        self.assertEqual(source, "rerank")
        self.assertLessEqual(len(items), 1)
        self.assertTrue(all(item["kind"] in {"style", "jargon"} for item in items))

    def test_rerank_uses_configured_provider(self):
        selector = SmartSelector(
            FakeDataManager(),
            FakeContext(),
            {"max_injected_items": 1, "rerank_provider_id": "fast"},
        )
        items, source = asyncio.run(selector.select("chat", "好耶！"))
        self.assertEqual(source, "rerank")
        self.assertTrue(items)

    def test_unapproved_items_are_not_retrieved(self):
        data = FakeDataManager()
        data.get_universal_for_session = lambda _session_id: [
            {"content": "待审核表达", "approved": False}
        ]
        data.get_contextual_for_session = lambda _session_id: []
        data.get_specific_for_session = lambda _session_id: []
        selector = SmartSelector(data, FakeContext(), {})
        self.assertEqual(selector.retrieve("chat", "待审核表达"), [])

    def test_excluded_items_are_not_selected(self):
        selector = SmartSelector(FakeDataManager(), FakeContext(), {})
        excluded = {selector.item_key(selector._items("chat")[0])}
        items, _ = asyncio.run(
            selector.select("chat", "短句 好耶", excluded_keys=excluded)
        )
        self.assertTrue(items)
        self.assertNotIn(excluded.pop(), {selector.item_key(item) for item in items})

    def test_render_has_hard_character_limit(self):
        selector = SmartSelector(
            FakeDataManager(), FakeContext(), {"max_injected_chars": 200}
        )
        items = selector._items("chat")
        items.append({"kind": "style", "level": "universal", "content": "x" * 400})
        rendered = selector.render(items)
        self.assertLessEqual(len(rendered), 200)


if __name__ == "__main__":
    unittest.main()
