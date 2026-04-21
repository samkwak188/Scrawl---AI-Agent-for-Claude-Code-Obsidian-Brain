import unittest

from nemoclaw.instagram_patterns import detect_gated_pattern


class DetectGatedPatternTests(unittest.TestCase):
    def test_comment_keyword_does_not_truncate_into_next_word(self) -> None:
        caption = (
            'Comment "MENTOR" if you want help getting these certifications '
            "#cybersecurity"
        )
        self.assertEqual(detect_gated_pattern(caption), ("comment_keyword", "MENTOR"))

    def test_comment_keyword_with_and_phrase(self) -> None:
        caption = "Comment GUIDE and I will send the resource."
        self.assertEqual(detect_gated_pattern(caption), ("comment_keyword", "GUIDE"))

    def test_drop_keyword_with_if_phrase(self) -> None:
        caption = 'Drop "ROADMAP" if you want the checklist.'
        self.assertEqual(detect_gated_pattern(caption), ("comment_keyword", "ROADMAP"))


if __name__ == "__main__":
    unittest.main()
