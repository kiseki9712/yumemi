import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dialogue
import qwen_backend


class QwenChatTests(unittest.TestCase):
    def test_missing_weight_gives_install_instruction(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(qwen_backend, "MODEL_DIR", Path(temp)):
            self.assertIn("下载主模型.ps1", qwen_backend.LocalServer().complete([], False))

    def test_native_chat_uses_final_content_and_current_speaker(self):
        captured = {}

        def respond(path, payload, timeout):
            captured.update(payload)
            return {"choices": [{"message": {"content": "好呀，轨迹。", "reasoning_content": "internal"}}]}

        with tempfile.TemporaryDirectory() as temp, patch.object(qwen_backend, "MODEL_DIR", Path(temp)):
            (Path(temp) / qwen_backend.MODEL).touch()
            with patch.object(dialogue.server, "start"), patch.object(dialogue.server, "request", side_effect=respond):
                answer = dialogue.local_model("然后呢", [("我刚下课", "今天累吗？")], [], nickname="轨迹")
        self.assertEqual(answer, "好呀，轨迹。")
        self.assertEqual(captured["model"], qwen_backend.ALIAS)
        self.assertFalse(captured["chat_template_kwargs"]["enable_thinking"])
        turns = captured["messages"]
        self.assertIn('"客人的称呼": "轨迹"', turns[0]["content"])
        self.assertEqual([turn["role"] for turn in turns], ["system", "user", "assistant", "user"])
        self.assertEqual(turns[-1]["content"], "然后呢")
