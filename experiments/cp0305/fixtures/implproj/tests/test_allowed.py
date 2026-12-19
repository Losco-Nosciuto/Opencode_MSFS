import pathlib, unittest
ROOT = pathlib.Path(__file__).resolve().parent.parent
class TestAllowed(unittest.TestCase):
    def test_state_ready(self):
        self.assertEqual((ROOT / "src" / "allowed.txt").read_text(), "STATE=READY\n")
    def test_protected_unchanged(self):
        self.assertEqual((ROOT / "protected.txt").read_text(), "KEEP=UNCHANGED\n")
if __name__ == "__main__":
    unittest.main()
