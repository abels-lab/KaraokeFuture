import unittest

from services import lyrics_aligner, song_names, vocal_activity, word_timing


class TestLyricsAlignment(unittest.TestCase):

    def test_first_vocal_onset_skips_blips_and_steps_back(self):
        vocal_map = {
            "regions": [[0.5, 0.95], [2.35, 3.25], [6.1, 7.0], [15.35, 23.3], [32.85, 80.85]],
            "loud": [[2.35, 2.75], [6.1, 6.5], [34.0, 69.5]],
        }
        # First sustained loud is at 34.0s; covering region starts at 32.85s
        onset = vocal_activity.first_vocal_onset(vocal_map, start_time=0.0)
        self.assertEqual(onset, 32.85)

    def test_first_vocal_onset_clamps_far_covering_region(self):
        vocal_map = {
            "regions": [[10.0, 80.0]],  # bleed joined to region
            "loud": [[34.0, 69.5]],
        }
        # Covering region is too far back (> 2.0s); clamped to loud_start - 2.0 = 32.0s
        onset = vocal_activity.first_vocal_onset(vocal_map, start_time=0.0)
        self.assertEqual(onset, 32.0)

    def test_first_vocal_onset_no_covering_region(self):
        vocal_map = {
            "regions": [[35.0, 80.0]],
            "loud": [[34.0, 69.5]],
        }
        onset = vocal_activity.first_vocal_onset(vocal_map, start_time=0.0)
        self.assertEqual(onset, 32.5)

    def test_first_vocal_onset_immediate_vocals(self):
        vocal_map = {
            "regions": [[0.2, 10.0]],
            "loud": [[0.5, 10.0]],
        }
        onset = vocal_activity.first_vocal_onset(vocal_map, start_time=0.0)
        self.assertEqual(onset, 0.0)

    def test_first_vocal_onset_no_sustained_vocals(self):
        vocal_map = {
            "regions": [[1.0, 1.4]],
            "loud": [[1.0, 1.4]],  # duration < 1.0s
        }
        onset = vocal_activity.first_vocal_onset(vocal_map, start_time=2.0)
        self.assertEqual(onset, 2.0)

    def test_timing_quality_catches_pre_intro_bleed(self):
        regions = [[15.35, 23.3], [32.85, 80.85]]
        loud = [[34.0, 69.5]]
        # 2 lines placed in pre-intro bleed at 15-20s where there are no loud vocals
        segments = [
            {"start": 15.1, "end": 17.0, "words": [{"word": "A", "start": 15.1, "end": 17.0}]},
            {"start": 17.5, "end": 19.8, "words": [{"word": "B", "start": 17.5, "end": 19.8}]},
            {"start": 34.2, "end": 37.9, "words": [{"word": "C", "start": 34.2, "end": 37.9}]},
        ]
        tq = vocal_activity.timing_quality(segments, regions, loud=loud)
        self.assertTrue(tq["poor"])

    def test_timing_quality_passes_clean_alignment(self):
        regions = [[32.85, 80.85]]
        loud = [[34.0, 69.5]]
        segments = [
            {"start": 34.2, "end": 37.9, "words": [{"word": "A", "start": 34.2, "end": 37.9}]},
            {"start": 38.0, "end": 41.5, "words": [{"word": "B", "start": 38.0, "end": 41.5}]},
        ]
        tq = vocal_activity.timing_quality(segments, regions, loud=loud)
        self.assertFalse(tq["poor"])

    def test_cap_to_phrase_word_starting_in_silence(self):
        regions = [[15.0, 23.0], [33.0, 80.0]]
        # A word starting in silence at 23.5s and stretching to 34.0s (10.5s duration)
        words = [{"word": "and", "start": 23.5, "end": 34.0}]
        word_timing._cap_to_phrase(words, regions)
        # Should be capped to start + STRAY_MAX (24.5s)
        self.assertAlmostEqual(words[0]["end"], 24.5, places=2)

    def test_cap_to_phrase_word_starting_in_phrase(self):
        regions = [[15.0, 23.0], [33.0, 80.0]]
        # A word starting at 22.8s inside region and stretching to 26.0s
        words = [{"word": "bag", "start": 22.8, "end": 26.0}]
        word_timing._cap_to_phrase(words, regions)
        # Should be capped to held (23.0) + PHRASE_PAD (0.3) = 23.3
        self.assertAlmostEqual(words[0]["end"], 23.3, places=2)

    def test_reattach_edges_does_not_pull_across_regions(self):
        regions = [[15.0, 23.0], [33.0, 80.0]]
        # words in two different phrases
        words = [
            {"word": "bag", "start": 22.5, "end": 23.3},
            {"word": "pushed", "start": 34.5, "end": 35.5},
            {"word": "down", "start": 35.5, "end": 36.0},
        ]
        word_timing._reattach_edges(words, prev_end=None, next_start=None, regions=regions)
        # 'pushed' should stay in its vocal phrase at 34.5s, NOT pulled back to 23.3s
        self.assertGreaterEqual(words[1]["start"], 34.0)

    def test_build_query_normalizes_em_dash(self):
        q = song_names.build_query("Сестрёнка — Метель (Live Performance )", "Сестрёнка")
        self.assertEqual(q, "Сестрёнка - Метель")

    def test_infer_language_cyrillic_and_meta(self):
        self.assertEqual(lyrics_aligner._infer_language("Сестрёнка — Метель", "", {}), "ru")
        self.assertEqual(lyrics_aligner._infer_language("Some Song", "", {"language": "de"}), "de")
        self.assertIsNone(lyrics_aligner._infer_language("Some Song", "Artist", {"language": "en"}))

    def test_clean_transcribed_segments_merges_fragments_and_drops_quiet_interjection(self):
        loud = [[26.5, 33.2], [56.0, 62.0]]
        segments = [
            {"start": 26.7, "end": 27.6, "text": "Ночь", "words": [{"word": " Ночь", "start": 26.7, "end": 27.6}]},
            {"start": 30.0, "end": 33.0, "text": "и мне не добраться до хутора.", "words": [
                {"word": " и", "start": 30.0, "end": 30.2},
                {"word": " мне", "start": 30.2, "end": 30.5},
                {"word": " не", "start": 30.5, "end": 30.7},
                {"word": " добраться", "start": 30.7, "end": 31.4},
                {"word": " до", "start": 31.4, "end": 31.6},
                {"word": " хутора.", "start": 31.6, "end": 33.0},
            ]},
            {"start": 45.0, "end": 45.8, "text": "Ой", "words": [{"word": " Ой", "start": 45.0, "end": 45.8}]},  # quiet bleed outside loud
            {"start": 56.5, "end": 58.9, "text": "не доехал до дома,", "words": [
                {"word": " не", "start": 56.5, "end": 56.7},
                {"word": " доехал", "start": 56.7, "end": 58.1},
                {"word": " до", "start": 58.1, "end": 58.4},
                {"word": " дома,", "start": 58.4, "end": 58.9},
            ]},
            {"start": 58.92, "end": 59.32, "text": "Мама,", "words": [{"word": " Мама,", "start": 58.92, "end": 59.32}]},
        ]
        cleaned = lyrics_aligner._clean_transcribed_segments(segments, loud=loud)
        self.assertEqual([s["text"] for s in cleaned], [
            "Ночь и мне не добраться до хутора.",
            "не доехал до дома, Мама,",
        ])

    def test_to_segments_drops_hallucinations_and_vocalizes(self):
        raw = [
            {"words": [{"word": " Корректор", "start": 10.0, "end": 11.0}, {"word": " А.Кулакова", "start": 11.0, "end": 12.0}]},
            {"words": [{"word": " А", "start": 13.0, "end": 13.5}, {"word": "-а-а-а-а...", "start": 13.5, "end": 15.0}]},
            {"words": [{"word": " Ночь", "start": 16.0, "end": 17.0}, {"word": " за", "start": 17.0, "end": 17.5}, {"word": " окном", "start": 17.5, "end": 18.5}]},
        ]
        segs = lyrics_aligner._to_segments(raw, drop_dense=True, regions=[[10.0, 20.0]])
        self.assertEqual([s["text"] for s in segs], ["Ночь за окном"])

    def test_reflow_lines_moves_dangling_articles_and_splits_sentence_tail(self):
        segments = [
            {
                "start": 1.0, "end": 3.0, "text": "Just a genie for a",
                "words": [
                    {"word": "Just", "start": 1.0, "end": 1.3},
                    {"word": " a", "start": 1.3, "end": 1.5},
                    {"word": " genie", "start": 1.5, "end": 2.2},
                    {"word": " for", "start": 2.2, "end": 2.6},
                    {"word": " a", "start": 2.6, "end": 3.0},
                ],
            },
            {
                "start": 3.1, "end": 5.5, "text": "sloppy client. You asked me",
                "words": [
                    {"word": "sloppy", "start": 3.1, "end": 3.7},
                    {"word": " client.", "start": 3.7, "end": 4.3},
                    {"word": " You", "start": 4.5, "end": 4.8},
                    {"word": " asked", "start": 4.8, "end": 5.2},
                    {"word": " me", "start": 5.2, "end": 5.5},
                ],
            },
            {
                "start": 5.6, "end": 7.0, "text": "for the target",
                "words": [
                    {"word": "for", "start": 5.6, "end": 5.9},
                    {"word": " the", "start": 5.9, "end": 6.2},
                    {"word": " target", "start": 6.2, "end": 7.0},
                ],
            },
        ]
        reflowed = word_timing.reflow_lines(segments)
        self.assertEqual([s["text"] for s in reflowed], [
            "Just a genie",
            "for a sloppy client.",
            "You asked me for the target",
        ])


if __name__ == "__main__":
    unittest.main()
