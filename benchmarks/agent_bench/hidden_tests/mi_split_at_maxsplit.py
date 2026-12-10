import unittest

from more_itertools import split_at


class HiddenTest(unittest.TestCase):
    def test_maxsplit_one(self):
        self.assertEqual(list(split_at('abcbcbd', lambda c: c == 'b', maxsplit=1)),
                         [['a'], ['c', 'b', 'c', 'b', 'd']])

    def test_maxsplit_two(self):
        self.assertEqual(list(split_at('abcbcbd', lambda c: c == 'b', maxsplit=2)),
                         [['a'], ['c'], ['c', 'b', 'd']])

    def test_unlimited(self):
        self.assertEqual(list(split_at('abcbcbd', lambda c: c == 'b')),
                         [['a'], ['c'], ['c'], ['d']])
