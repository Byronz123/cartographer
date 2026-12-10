import unittest
import warnings

import more_itertools
import more_itertools.more as more
import more_itertools.recipes as recipes


class HiddenTest(unittest.TestCase):
    def test_renamed(self):
        self.assertTrue(hasattr(recipes, '_zip_strict'))
        self.assertFalse(hasattr(recipes, '_zip_equal'))
        self.assertFalse(hasattr(more, '_zip_equal'))

    def test_generator_untouched(self):
        self.assertTrue(hasattr(recipes, '_zip_equal_generator'))

    def test_behaviour_unchanged(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            self.assertEqual(list(more_itertools.zip_equal([1, 2], [3, 4])), [(1, 3), (2, 4)])
            with self.assertRaises(more_itertools.UnequalIterablesError):
                list(more_itertools.zip_equal([1], [1, 2]))
        self.assertEqual(list(more_itertools.zip_broadcast([1, 2], 3, strict=True)), [(1, 3), (2, 3)])
