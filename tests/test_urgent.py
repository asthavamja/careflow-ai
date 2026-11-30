import unittest

from agents.urgent import find_urgent_phrases


class UrgentPhraseTests(unittest.TestCase):
    def test_phrase_matching_normalizes_case_and_punctuation(self):
        self.assertEqual(
            find_urgent_phrases(
                "Severe CHEST-pain, and trouble breathing!",
                ["chest pain", "trouble breathing"],
            ),
            ["chest pain", "trouble breathing"],
        )

    def test_phrase_matching_does_not_match_inside_a_larger_word(self):
        self.assertEqual(
            find_urgent_phrases("The patient used a painkiller.", ["pain"]),
            [],
        )
        self.assertEqual(
            find_urgent_phrases("The patient reports severe pain!", ["pain"]),
            ["pain"],
        )


if __name__ == "__main__":
    unittest.main()
