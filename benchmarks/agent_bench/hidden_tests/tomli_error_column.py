import unittest

import tomli


class HiddenTest(unittest.TestCase):
    def position(self, doc):
        with self.assertRaises(tomli.TOMLDecodeError) as cm:
            tomli.loads(doc)
        return cm.exception.lineno, cm.exception.colno

    def test_second_line(self):
        self.assertEqual(self.position('a = 1\nb = ?'), (2, 5))

    def test_first_line(self):
        self.assertEqual(self.position('b = ?'), (1, 5))

    def test_third_line(self):
        self.assertEqual(self.position('a = 1\nb = 2\nccc = ?'), (3, 7))
