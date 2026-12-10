import unittest

from more_itertools import chunked


class HiddenTest(unittest.TestCase):
    def test_strict_raises_on_short_last_chunk(self):
        with self.assertRaises(ValueError):
            list(chunked(range(7), 3, strict=True))

    def test_strict_divisible_still_works(self):
        self.assertEqual(list(chunked(range(6), 3, strict=True)), [[0, 1, 2], [3, 4, 5]])

    def test_not_strict_keeps_short_chunk(self):
        self.assertEqual(list(chunked(range(7), 3)), [[0, 1, 2], [3, 4, 5], [6]])
