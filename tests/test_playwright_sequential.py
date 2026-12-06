import unittest
import json
import threading
import time
from ballontranslator.modules.translators.trans_playwrigt import (
    TranslationTask,
    TransGemini,
    GeminiBrowserWorker,
    AIStudioBrowserWorker,
    _extract_json_block,
    _parse_or_repair_json,
    _extract_translations_from_data,
    _calculate_timeout,
    _sleep_with_stop,
    _build_results,
    DeepLBrowserWorker,
)

class TestPlaywrightSequential(unittest.TestCase):

    def test_concate_text_is_false(self):
        """Ensure concate_text is False so BaseTranslator passes raw block lists."""
        t = TransGemini(lang_source="English", lang_target="Bahasa Indonesia", raise_unsupported_lang=False)
        self.assertFalse(t.concate_text)

    def test_translation_task_mode(self):
        task_default = TranslationTask(["Hello"], "Indonesian", "", "English")
        self.assertEqual(task_default.mode, "Batch")

        task_seq = TranslationTask(["Hello"], "Indonesian", "", "English", mode="Sequential")
        self.assertEqual(task_seq.mode, "Sequential")

    def test_trans_gemini_mode_param(self):
        t = TransGemini(lang_source="English", lang_target="Bahasa Indonesia", raise_unsupported_lang=False)
        self.assertEqual(t.mode, "Batch")
        self.assertIn("mode", t.params)
        self.assertEqual(t.params["mode"]["options"], ["Batch", "Sequential"])

        t.updateParam("mode", "Sequential")
        self.assertEqual(t.mode, "Sequential")

    def test_ai_studio_provider_option(self):
        t = TransGemini(lang_source="English", lang_target="Bahasa Indonesia", raise_unsupported_lang=False)
        self.assertIn("AI Studio", t.params["provider"]["options"])
        t.params["provider"]["value"] = "AI Studio"
        self.assertEqual(t.provider, "AI Studio")
        self.assertIn("aistudio_profile_instance_", t.profile_path)
        self.assertEqual(
            AIStudioBrowserWorker.CHAT_URL,
            "https://aistudio.google.com/prompts/new_chat?model=gemini-flash-lite-latest",
        )
        self.assertFalse(AIStudioBrowserWorker.SEND_WITH_ENTER)

    def test_response_lookup_prefers_token_over_trailing_dom_node(self):
        class Response:
            def __init__(self, text):
                self.text = text

            def inner_text(self):
                return self.text

        class Page:
            def query_selector_all(self, _selector):
                return [
                    Response("older answer"),
                    Response('{"batch_id":"BTCH_new","translations":[]}'),
                    Response("Copy response"),
                ]

        worker = GeminiBrowserWorker("/tmp/profile", 1)
        response = worker._current_response_text(Page(), ["older answer"], "BTCH_new")
        self.assertIn("BTCH_new", response)

    def test_batch_accepts_new_valid_json_without_echoed_token(self):
        class Response:
            def __init__(self, text):
                self.text = text

            def inner_text(self):
                return self.text

        class Page:
            sent = False

            def wait_for_selector(self, _selector, timeout):
                return None

            def query_selector_all(self, _selector):
                old = Response("older answer")
                if not self.sent:
                    return [old]
                return [
                    old,
                    Response('{"translations":[{"id":1,"translation":"Halo"}]}'),
                    Response("Copy response"),
                ]

        page = Page()
        worker = GeminiBrowserWorker("/tmp/profile", 1)
        worker._send_text_to_chat = lambda *_args, **_kwargs: setattr(page, "sent", True) or True
        task = TranslationTask(["Hello"], "Indonesian", "", "English", timeout=1)

        self.assertEqual(worker._do_translate_batch(page, task), ["Halo"])

    def test_single_item_json_parsing(self):
        item_id = 1
        token = "ID_1_abcd"
        raw_json = json.dumps({
            "batch_id": token,
            "translations": [{"id": item_id, "translation": "Halo Dunia"}]
        })
        extracted = _extract_json_block(raw_json)
        res = _parse_or_repair_json(extracted, instance_id=1)
        self.assertIsNotNone(res)
        self.assertEqual(res["translations"][0]["id"], 1)
        self.assertEqual(res["translations"][0]["translation"], "Halo Dunia")

    def test_key_as_id_contract_parsing(self):
        """Align with BallonsTranslator LLM contract: {"1": "Halo Dunia", "2": "Baris Dua"}."""
        raw_json = json.dumps({
            "1": "Halo Dunia",
            "2": "Baris Dua"
        })
        extracted = _extract_json_block(raw_json)
        res = _parse_or_repair_json(extracted, instance_id=1)
        self.assertIsNotNone(res)
        translations = res["translations"]
        self.assertEqual(len(translations), 2)
        self.assertEqual(translations[0], {"id": 1, "translation": "Halo Dunia"})
        self.assertEqual(translations[1], {"id": 2, "translation": "Baris Dua"})

    def test_extract_translations_formats(self):
        # Format 1: dict with key as ID {"translations": {"1": "A", "2": "B"}}
        t1 = _extract_translations_from_data({"translations": {"1": "A", "2": "B"}})
        self.assertEqual(t1["translations"], [{"id": 1, "translation": "A"}, {"id": 2, "translation": "B"}])

        # Format 2: single dict {"translation": "Single"}
        t2 = _extract_translations_from_data({"translation": "Single"})
        self.assertEqual(t2["translations"], [{"id": 1, "translation": "Single"}])

        # Format 3: plain list of strings ["A", "B"]
        t3 = _extract_translations_from_data(["A", "B"])
        self.assertEqual(t3["translations"], [{"id": 1, "translation": "A"}, {"id": 2, "translation": "B"}])

        # Format 4: list of dicts [{"id": 1, "translation": "A"}]
        t4 = _extract_translations_from_data([{"id": 1, "translation": "A"}])
        self.assertEqual(t4["translations"], [{"id": 1, "translation": "A"}])

    def test_sequential_build_results(self):
        # Direct list without ## (standard concate_text=False behavior)
        src_list_direct = ["First line", "Second line", "Third line"]
        translations_direct = [
            {"id": 1, "translation": "Baris Pertama"},
            {"id": 2, "translation": "Baris Kedua"},
            {"id": 3, "translation": "Baris Ketiga"}
        ]
        res_direct = _build_results(src_list_direct, translations_direct)
        self.assertEqual(res_direct, ["Baris Pertama", "Baris Kedua", "Baris Ketiga"])

        # Backward compatibility: text containing ##
        src_list_split = ["First line ## Second line", "Third line"]
        translations_split = [
            {"id": 1, "translation": "Baris Pertama"},
            {"id": 2, "translation": "Baris Kedua"},
            {"id": 3, "translation": "Baris Ketiga"}
        ]
        res_split = _build_results(src_list_split, translations_split)
        self.assertEqual(res_split, [
            "Baris Pertama ## Baris Kedua",
            "Baris Ketiga"
        ])

    def test_stop_event_handling(self):
        t = TransGemini(lang_source="English", lang_target="Bahasa Indonesia", raise_unsupported_lang=False)
        stop_event = threading.Event()
        t.set_stop_event(stop_event)
        self.assertEqual(t.stop_event, stop_event)

        # _sleep_with_stop should return immediately when stopped
        stop_event.set()
        start = time.time()
        interrupted = _sleep_with_stop(5.0, stop_event)
        elapsed = time.time() - start
        self.assertTrue(interrupted)
        self.assertLess(elapsed, 0.5)

    def test_calculate_timeout(self):
        # Base timeout scales dynamically with item count and character count
        t_batch_1 = _calculate_timeout(["Hello"], base_timeout=60, mode="Batch")
        t_batch_long = _calculate_timeout(["A" * 2000], base_timeout=60, mode="Batch")
        self.assertGreater(t_batch_long, t_batch_1)

        t_seq_1 = _calculate_timeout(["Hello"], base_timeout=60, mode="Sequential")
        t_seq_5 = _calculate_timeout(["Hello"] * 5, base_timeout=60, mode="Sequential")
        self.assertGreater(t_seq_5, t_seq_1)
        self.assertGreaterEqual(t_seq_5, 60)

    def test_deepl_lang_mapping(self):
        self.assertEqual(DeepLBrowserWorker._map_lang_code("日本語"), "ja")
        self.assertEqual(DeepLBrowserWorker._map_lang_code("English"), "en")
        self.assertEqual(DeepLBrowserWorker._map_lang_code("简体中文"), "zh")
        self.assertEqual(DeepLBrowserWorker._map_lang_code("繁體中文"), "zh")
        self.assertEqual(DeepLBrowserWorker._map_lang_code("Bahasa Indonesia"), "id")
        self.assertEqual(DeepLBrowserWorker._map_lang_code("auto"), "auto")

    def test_json_repair_reversed_key_order(self):
        raw = '[{"translation": "He said \\"hello\\"", "id": 1}, {"translation": "world", "id": 2}]'
        res = _parse_or_repair_json(raw, instance_id=1)
        self.assertIsNotNone(res)
        self.assertEqual(len(res["translations"]), 2)
        self.assertEqual(res["translations"][0]["id"], 1)
        self.assertEqual(res["translations"][0]["translation"], 'He said "hello"')
        self.assertEqual(res["translations"][1]["id"], 2)
        self.assertEqual(res["translations"][1]["translation"], 'world')

    def test_extract_json_block_quotes_and_braces(self):
        text = "Leading text {'id': 1, 'text': 'nested { braces } here'} trailing text"
        extracted = _extract_json_block(text)
        self.assertEqual(extracted, "{'id': 1, 'text': 'nested { braces } here'}")

    def test_is_user_element_filtering(self):
        class MockElement:
            def __init__(self, is_user=False, text=""):
                self.is_user = is_user
                self.text = text

            def evaluate(self, script):
                return self.is_user

            def inner_text(self):
                return self.text

        class MockPage:
            def query_selector_all(self, selector):
                return [
                    MockElement(is_user=True, text='User prompt {"batch_id": "1"}'),
                    MockElement(is_user=False, text='Model response {"batch_id": "1"}')
                ]

        worker = AIStudioBrowserWorker("/tmp/profile", 1)
        texts = worker._extract_all_candidate_texts(MockPage())
        self.assertEqual(len(texts), 1)
        self.assertIn("Model response", texts[0])

    def test_batch_waits_while_generating(self):
        class MockElement:
            def __init__(self, text):
                self.text = text

            def evaluate(self, script):
                return False

            def inner_text(self):
                return self.text

        class MockPage:
            def __init__(self):
                self.sent = False
                self.polls_after_send = 0

            def wait_for_selector(self, _sel, timeout=0):
                return None

            def query_selector_all(self, _sel):
                if not self.sent:
                    return [MockElement("initial response")]
                self.polls_after_send += 1
                if self.polls_after_send < 3:
                    # Incomplete streaming response during generation
                    return [MockElement('{"translations":[{"id":1,"translation":"Par')]
                # Final complete response
                return [MockElement('{"translations":[{"id":1,"translation":"Part One"}]}')]

        page = MockPage()
        worker = AIStudioBrowserWorker("/tmp/profile", 1)
        worker._send_text_to_chat = lambda *_args, **_kwargs: setattr(page, "sent", True) or True
        # Simulate is_generating=True during the first 2 polls after sending
        worker._is_generating = lambda p: p.polls_after_send < 3

        task = TranslationTask(["Input"], "Indonesian", "", "English", timeout=5)
        res = worker._do_translate_batch(page, task)
        self.assertEqual(res, ["Part One"])

    def test_extract_all_candidate_texts_uses_page_evaluate_when_available(self):
        class FastPage:
            def __init__(self):
                self.evaluate_calls = 0

            def evaluate(self, _script, arg):
                self.evaluate_calls += 1
                self.arg = arg
                return ['{"translations":[{"id":1,"translation":"Fast"}]}']

            def query_selector_all(self, _sel):
                raise AssertionError("query_selector_all should not be called when evaluate succeeds")

        page = FastPage()
        worker = GeminiBrowserWorker("/tmp/profile", 1)
        texts = worker._extract_all_candidate_texts(page)
        self.assertEqual(page.evaluate_calls, 1)
        self.assertEqual(texts, ['{"translations":[{"id":1,"translation":"Fast"}]}'])

    def test_batch_rejects_mismatched_batch_id_and_accepts_repair(self):
        class MockPage:
            def __init__(self):
                self.prompts = []
                self.token = ""

            def wait_for_selector(self, _sel, timeout=0):
                return None

            def query_selector_all(self, _sel):
                class Resp:
                    def __init__(self, text):
                        self.text = text

                    def inner_text(self):
                        return self.text

                if not self.prompts:
                    return []
                if len(self.prompts) == 1:
                    # First response has unparseable JSON but carries the batch_token
                    return [Resp(f'{self.token} totally broken output without json')]
                # Second response (after repair prompt) returns valid JSON
                return [
                    Resp(f'{self.token} totally broken output without json'),
                    Resp(f'{{"batch_id":"{self.token}","translations":[{{"id":1,"translation":"Fixed"}}]}}'),
                ]

        page = MockPage()
        worker = GeminiBrowserWorker("/tmp/profile", 1)

        def fake_send(_page, _sel, text, stop_event=None):
            page.prompts.append(text)
            for line in text.splitlines():
                if line.startswith("IDENTIFIER: "):
                    page.token = line.split("IDENTIFIER: ", 1)[1].strip()
                    break
            return True

        worker._send_text_to_chat = fake_send
        task = TranslationTask(["Input"], "Indonesian", "", "English", timeout=5)
        res = worker._do_translate_batch(page, task)
        self.assertEqual(len(page.prompts), 2)
        self.assertEqual(res, ["Fixed"])

    def test_dismiss_modals_isolates_click_failures_and_clicks_not_now(self):
        class FailingBtn:
            def is_visible(self):
                return True

            def click(self, timeout=None):
                raise TimeoutError("intercepted by backdrop")

        class NotNowBtn:
            def __init__(self):
                self.clicks = 0
                self.timeouts = []

            def is_visible(self):
                return True

            def click(self, timeout=None):
                self.clicks += 1
                self.timeouts.append(timeout)

        class MockPage:
            def __init__(self, buttons):
                self.buttons = buttons
                self.last_selector = ""

            def query_selector_all(self, sel):
                self.last_selector = sel
                return self.buttons

        not_now_btn = NotNowBtn()
        page = MockPage([FailingBtn(), not_now_btn])
        worker = GeminiBrowserWorker("/tmp/profile", 1)

        self.assertTrue(worker._dismiss_modals(page))
        self.assertEqual(not_now_btn.clicks, 1)
        self.assertEqual(not_now_btn.timeouts, [1500])
        self.assertIn("[role='button']:has-text('Not now')", page.last_selector)
        self.assertIn("mat-dialog-container button:has-text('Clear')", page.last_selector)
        self.assertNotIn(", button:has-text('Clear'),", page.last_selector)

    def test_do_translate_dismisses_post_response_modals(self):
        worker = GeminiBrowserWorker("/tmp/profile", 1)
        dismiss_calls = []
        worker._do_translate_batch = lambda _page, _task: ["Translated"]
        worker._dismiss_modals = lambda page: dismiss_calls.append(page) or True

        sentinel_page = object()
        task = TranslationTask(["Input"], "Indonesian", "", "English", timeout=5)
        res = worker._do_translate(sentinel_page, task)
        self.assertEqual(res, ["Translated"])
        self.assertEqual(dismiss_calls, [sentinel_page])

    def test_send_text_to_chat_recovers_when_click_triggers_modal(self):
        class MockBox:
            def __init__(self):
                self.clicks = 0

            def click(self, timeout=None):
                self.clicks += 1

            def evaluate(self, _script):
                return True

            def fill(self, _text):
                pass

        class MockKeyboard:
            def press(self, _key):
                pass

            def insert_text(self, _text):
                pass

        class MockPage:
            def __init__(self, box):
                self.box = box
                self.keyboard = MockKeyboard()

            def query_selector(self, _sel):
                return self.box

            def query_selector_all(self, _sel):
                return []

        box = MockBox()
        page = MockPage(box)
        worker = GeminiBrowserWorker("/tmp/profile", 1)
        # First call (before click): False; second call (after click triggered modal): True
        modal_states = iter([False, True])
        worker._dismiss_modals = lambda _page: next(modal_states, False)

        ok = worker._send_text_to_chat(page, "textarea", "hello")
        self.assertTrue(ok)
        self.assertEqual(box.clicks, 2)

    def test_send_text_to_chat_dismisses_modal_appeared_during_typing_and_send(self):
        class MockBox:
            def __init__(self):
                self.clicks = 0

            def click(self, timeout=None):
                self.clicks += 1

            def evaluate(self, _script):
                return False

        class MockSendBtn:
            def __init__(self):
                self.clicks = 0

            def is_visible(self):
                return True

            def is_enabled(self):
                return True

            def click(self, timeout=None):
                self.clicks += 1
                if self.clicks == 1:
                    raise TimeoutError("intercepted by login modal")

        class MockKeyboard:
            def __init__(self):
                self.events = []

            def press(self, key):
                self.events.append(("press", key))

            def insert_text(self, text):
                self.events.append(("insert", text))

        class MockPage:
            def __init__(self, box, send_btn):
                self.box = box
                self.send_btn = send_btn
                self.keyboard = MockKeyboard()

            def query_selector(self, _sel):
                return self.box

            def query_selector_all(self, _sel):
                return [self.send_btn]

        box = MockBox()
        send_btn = MockSendBtn()
        page = MockPage(box, send_btn)
        worker = GeminiBrowserWorker("/tmp/profile", 1)
        # 1: before click -> False; 2: after click -> False; 3: after typing -> True; 4: after send blocked -> True
        modal_states = iter([False, False, True, True])
        worker._dismiss_modals = lambda _page: next(modal_states, False)

        ok = worker._send_text_to_chat(page, "div[contenteditable='true']", "hello")
        self.assertTrue(ok)
        self.assertEqual(box.clicks, 3)
        self.assertEqual(send_btn.clicks, 2)
        self.assertEqual(page.keyboard.events.count(("press", "Enter")), 2)

    def test_dismiss_and_resubmit_if_pending_submits_unsubmitted_prompt(self):
        class MockBox:
            def __init__(self, text):
                self.text = text
                self.clicks = 0

            def click(self, timeout=None):
                self.clicks += 1

            def inner_text(self):
                return self.text

        class MockSendBtn:
            def __init__(self):
                self.clicks = 0

            def is_visible(self):
                return True

            def is_enabled(self):
                return True

            def click(self, timeout=None):
                self.clicks += 1

        class MockKeyboard:
            def __init__(self):
                self.pressed = []

            def press(self, key):
                self.pressed.append(key)

        class MockPage:
            def __init__(self, box, send_btn):
                self.box = box
                self.send_btn = send_btn
                self.keyboard = MockKeyboard()

            def query_selector(self, _sel):
                return self.box

            def query_selector_all(self, _sel):
                return [self.send_btn]

        box = MockBox("IDENTIFIER: BTCH_abc123\nINPUT: ...")
        send_btn = MockSendBtn()
        page = MockPage(box, send_btn)
        worker = GeminiBrowserWorker("/tmp/profile", 1)
        worker._dismiss_modals = lambda _page: True
        worker._is_generating = lambda _page: False

        resubmitted = worker._dismiss_and_resubmit_if_pending(page, "div[contenteditable='true']", "BTCH_abc123")
        self.assertTrue(resubmitted)
        self.assertEqual(box.clicks, 1)
        self.assertEqual(page.keyboard.pressed, ["Enter"])
        self.assertEqual(send_btn.clicks, 1)

if __name__ == '__main__':
    unittest.main()
