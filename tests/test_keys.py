import os, sys, tempfile, unittest

os.environ.setdefault("CONVWATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import core

HERE = os.path.dirname(os.path.abspath(__file__))
HEAD = "name,key_id_hex,key_id_decimal,type,key\n"
AES = "0123456789ABCDEF" * 4


class ImportKeys(unittest.TestCase):
    def setUp(self):
        core.keys.clear()

    def results(self, text, save=True):
        rows, _ = core.import_keys(text, save)
        return [r["result"] for r in rows], rows

    def test_upper_lower_and_mixed_case_are_the_same_key(self):
        for text in (AES, AES.lower(), AES[:20].lower() + AES[20:], "0x" + AES, " ".join(AES[i:i + 4] for i in range(0, 64, 4))):
            core.keys.clear()
            self.assertEqual(self.results(f"{HEAD}A,1f,,aes-256,{text}\n")[0], ["new"])
            self.assertEqual(core.keys["001F"]["key"], AES.lower())

    def test_hex_or_decimal_id(self):
        r, rows = self.results(HEAD + f"A,,100,,{AES}\nB,00C8,200,des-xl,0123456789abcdef\nC,10,10,adp,0123456789\n")
        self.assertEqual(r, ["new", "new", "error"])
        self.assertEqual(sorted(core.keys), ["0064", "00C8"])
        self.assertIn("decimal 16", rows[2]["why"])

    def test_checking_saves_nothing_and_never_echoes_a_key(self):
        rows, fresh = core.import_keys(HEAD + f"A,1,,,{AES}\n", False)
        self.assertTrue(fresh)
        self.assertEqual(core.keys, {})
        self.assertNotIn(AES.lower(), str(rows).lower())

    def test_spreadsheet_damage_is_named(self):
        _, rows = self.results(HEAD + "A,1,,ADP,1.23E+09\nB,2,,ADP,12345678\nC,1.00E+03,,ADP,0123456789\n")
        self.assertTrue(all("Text" in r["why"] for r in rows), rows)

    def test_repeat_replace_rename_and_same(self):
        self.results(HEAD + f"A,1,,,{AES}\n")
        self.assertEqual(self.results(HEAD + f"A,1,,,{AES}\n")[0], ["same"])
        self.assertEqual(self.results(HEAD + f"B,1,,,{AES}\n")[0], ["renamed"])
        self.assertEqual(self.results(HEAD + f"B,1,,,{AES[::-1]}\nC,1,,,{AES}\n")[0], ["replaced", "error"])

    def test_sample_file_is_valid_and_imports_nothing(self):
        with open(os.path.join(HERE, "..", "web", "keys-sample.csv")) as f:
            text = f.read()
        self.assertEqual(self.results(text)[0], ["example"] * 4)
        self.assertEqual(core.keys, {})
        self.assertEqual(self.results(text.replace("EXAMPLE ", ""))[0], ["new"] * 4)

    def test_other_separators_and_a_missing_header(self):
        self.assertEqual(self.results((HEAD + f"A,1,,,{AES}\n").replace(",", ";"))[0], ["new"])
        with self.assertRaises(core.Bad):
            core.import_keys(f"A,1,,,{AES}\n", True)


class Tones(unittest.TestCase):
    def test_every_way_people_write_them(self):
        for text, want in (("754", "D754N"), ("DPL 754", "D754N"), ("d754n", "D754N"), ("754I", "D754I"), ("DCS 131", "D131N"), ("100", "100.0"),
                           ("PL 131.8", "131.8"), ("127.3 Hz", "127.3"), ("", "")):
            self.assertEqual(core.clean_tone(text), want, text)

    def test_ones_that_do_not_exist(self):
        for text in ("999", "DPL 100", "131", "tone"):
            with self.assertRaises(core.Bad):
                core.clean_tone(text)


if __name__ == "__main__":
    unittest.main()
