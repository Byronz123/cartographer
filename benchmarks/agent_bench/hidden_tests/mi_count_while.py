import unittest

import more_itertools
from more_itertools import count_while


class HiddenTest(unittest.TestCase):
    def test_counts_leading_matches(self):
        self.assertEqual(count_while([1, 3, 5, 2, 7], lambda x: x % 2), 3)

    def test_empty(self):
        self.assertEqual(count_while([], bool), 0)

    def test_all_match(self):
        self.assertEqual(count_while([1, 1, 1], bool), 3)

    def test_iterator_input(self):
        self.assertEqual(count_while(iter([1, 1, 0, 1]), bool), 2)

    def test_public_and_documented(self):
        self.assertIn('count_while', dir(more_itertools))
        self.assertTrue((count_while.__doc__ or '').strip())
