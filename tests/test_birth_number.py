"""The birth number check of forms: RCCheck called on the field itself, as the ČSSZ forms do."""
import unittest
import zipfile

from support import ROOT

from zfoengine import api as engine


class BirthNumberOfTheCsszForm(unittest.TestCase):
    def setUp(self):
        self.doc = engine.open_document(zipfile.ZipFile(ROOT / "samples/cssz-onz/form.zfo").read("form.fo"))

    def type_birth_number(self, value):
        return engine.handle(self.doc, "store_val",
                             {"field": "client.bno", "value": value, "input_id": "client.bno", "repe": ""})

    def problems_of_the_birth_number(self):
        return [problem for problem in self.doc.find_form_problems() if problem["field"] == "client.bno"]

    def messages_after_typing(self, value):
        return [answer["data"]["to_display"] for answer in self.type_birth_number(value) if answer.get("type") == "gtk"]

    def test_a_valid_birth_number_is_accepted_while_typing(self):
        for value in ("8001010006", "800101/0006"):
            with self.subTest(value=value):
                self.assertEqual(self.messages_after_typing(value), [])

    def test_an_invalid_birth_number_is_reported_while_typing(self):
        for value in ("8001010008", "80010100"):
            with self.subTest(value=value):
                messages = self.messages_after_typing(value)
                self.assertEqual(len(messages), 1)
                self.assertTrue(messages[0].startswith("Chybné rodné číslo"))

    def test_a_valid_birth_number_passes_the_check(self):
        self.type_birth_number("8001010006")
        self.assertEqual(self.problems_of_the_birth_number(), [])

    def test_an_invalid_birth_number_fails_the_check_with_the_forms_message(self):
        self.type_birth_number("8001010008")
        problems = self.problems_of_the_birth_number()
        self.assertEqual(len(problems), 1)
        self.assertIn("Chybné rodné číslo", problems[0]["message"])

    def test_the_whole_form_can_be_checked(self):
        answer = engine.handle(self.doc, "check_form", {})
        self.assertEqual([item["type"] for item in answer], ["check"])


if __name__ == "__main__":
    unittest.main()
