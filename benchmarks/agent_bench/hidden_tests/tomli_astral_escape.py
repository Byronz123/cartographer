import unittest

import tomli


class HiddenTest(unittest.TestCase):
    def test_astral_escape(self):
        self.assertEqual(tomli.loads('s = "\\U0001F600"')['s'], '\U0001F600')

    def test_bmp_escape(self):
        self.assertEqual(tomli.loads('s = "\\u00E9"')['s'], 'é')

    def test_surrogate_still_rejected(self):
        with self.assertRaises(tomli.TOMLDecodeError):
            tomli.loads('s = "\\uD800"')
