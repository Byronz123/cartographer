import unittest
from datetime import timedelta

import tomli


class HiddenTest(unittest.TestCase):
    def offset(self, value):
        return tomli.loads(f't = {value}')['t'].utcoffset()

    def test_negative(self):
        self.assertEqual(self.offset('1979-05-27T00:32:00-07:00'), timedelta(hours=-7))

    def test_positive(self):
        self.assertEqual(self.offset('1979-05-27T00:32:00+05:30'), timedelta(hours=5, minutes=30))

    def test_zulu(self):
        self.assertEqual(self.offset('1979-05-27T00:32:00Z'), timedelta(0))
