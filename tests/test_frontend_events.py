import unittest
from pathlib import Path


class FrontendEventTests(unittest.TestCase):
    def test_primary_buttons_have_event_bindings(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "web" / "index.html").read_text()
        js = (root / "web" / "app.js").read_text()
        required = {
            "assistantNew": "assistant.newConversation.onclick = newAssistantConversation",
            "assistantDelete": "assistant.deleteConversation.onclick = deleteAssistantConversation",
            "assistantCompact": "assistant.compact.onclick = compactAssistantConversation",
            "assistantSend": "assistant.send.onclick = submitAssistantQuestion",
            "uploadBtn": 'getElementById("uploadBtn").onclick = upload',
            "assistantModelFetch": "assistant.modelFetch.onclick = fetchAssistantModels",
            "assistantUnlock": "assistant.unlock.onclick = openAssistantAccess",
            "clearChatBtn": 'getElementById("clearChatBtn").onclick = clearAssistantConversation',
        }
        for element_id, binding in required.items():
            with self.subTest(element=element_id):
                self.assertIn(f'id="{element_id}"', html)
                self.assertIn(binding, js)

    def test_chat_controls_and_prompts_are_bound(self):
        root = Path(__file__).resolve().parents[1]
        js = (root / "web" / "app.js").read_text()
        self.assertIn("assistant.file.onchange = saveAssistantFileSelection", js)
        self.assertIn("assistant.model.onchange", js)
        self.assertIn("assistant.webSearch.onchange = updateAssistantControls", js)
        self.assertIn("assistant.prompts.onclick", js)
        self.assertIn("assistant.cancel.onclick = cancelAssistantAnalysis", js)
        self.assertIn('button[data-prompt]', js)
        self.assertIn("function clearAssistantConversation()", js)


if __name__ == "__main__":
    unittest.main()
