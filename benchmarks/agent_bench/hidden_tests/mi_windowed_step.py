import unittest

from more_itertools import windowed


class HiddenTest(unittest.TestCase):
    def test_no_extra_window(self):
        self.assertEqual(list(windowed([1, 2, 3, 4, 5], 3, step=2)), [(1, 2, 3), (3, 4, 5)])

    def test_padding_when_needed(self):
        self.assertEqual(list(windowed([1, 2, 3, 4, 5, 6], 3, step=2)),
                         [(1, 2, 3), (3, 4, 5), (5, 6, None)])

    def test_step_one(self):
        self.assertEqual(list(windowed([1, 2, 3, 4], 2)), [(1, 2), (2, 3), (3, 4)])
