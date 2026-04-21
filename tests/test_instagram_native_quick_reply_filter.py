"""Regression: DM quick-reply harvest must not treat headers / story rows as chips."""

import unittest

from nemoclaw.agents.instagram_native import _is_likely_dm_quick_reply


class QuickReplyFilterTests(unittest.TestCase):
    def test_rejects_back_and_story(self) -> None:
        self.assertFalse(_is_likely_dm_quick_reply("Back"))
        self.assertFalse(_is_likely_dm_quick_reply("Open story of wassimyounes_"))

    def test_rejects_thread_chrome(self) -> None:
        self.assertFalse(_is_likely_dm_quick_reply("Audio call"))
        self.assertFalse(_is_likely_dm_quick_reply("Video call"))
        self.assertFalse(_is_likely_dm_quick_reply("Persistent Menu"))

    def test_rejects_handle_and_message_fragments(self) -> None:
        self.assertFalse(_is_likely_dm_quick_reply("wassimyounes_"))
        self.assertFalse(
            _is_likely_dm_quick_reply(
                "If you're still curious, don't forget to tap the link ⬆️ I think you'll love it ❤️ ·"
            )
        )
        self.assertFalse(_is_likely_dm_quick_reply("54m"))

    def test_accepts_short_chips(self) -> None:
        self.assertTrue(_is_likely_dm_quick_reply("Send it to me"))
        self.assertTrue(_is_likely_dm_quick_reply("Get the guide"))
        self.assertTrue(_is_likely_dm_quick_reply("Yes please"))


if __name__ == "__main__":
    unittest.main()
