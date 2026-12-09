import math
import unittest

import tomli


class HiddenTest(unittest.TestCase):
    def test_negative_inf(self):
        value = tomli.loads('x = -inf')['x']
        self.assertTrue(math.isinf(value) and value < 0)

    def test_other_special_floats(self):
        doc = tomli.loads('a = inf\nb = +inf\nc = nan\nd = -nan\ne = +nan')
        self.assertTrue(math.isinf(doc['a']) and doc['a'] > 0)
        self.assertTrue(math.isinf(doc['b']) and doc['b'] > 0)
        self.assertTrue(all(math.isnan(doc[k]) for k in 'cde'))
