import argparse
import unittest

from main import port_number


class PortTest(unittest.TestCase):
    def test_port_range(self):
        for text in ("0", "8000", "65535"):
            self.assertEqual(port_number(text), int(text))
        for text in ("-1", "65536", "70000", "x", ""):
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                port_number(text)


if __name__ == "__main__":
    unittest.main()
