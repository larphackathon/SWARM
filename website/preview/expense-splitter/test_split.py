import unittest
from split import split

class SplitTests(unittest.TestCase):
    def test_even(self):
        self.assertEqual(split(30, 3), [10, 10, 10])
    def test_odd_cents(self):
        self.assertEqual(sum(split(10, 3)), 10)
    def test_rejects_zero_people(self):
        with self.assertRaises(ValueError):
            split(10, 0)
    def test_one(self):
        self.assertEqual(split(5, 1), [5])
