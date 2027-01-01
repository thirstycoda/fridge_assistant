"""find_dish: cooked dishes of a recipe, as the meal plan card matches them."""

import unittest

from tests.hastubs import load_module

dishes = load_module("dishes")


def dish(id_, name, location="freezer", notes="", portions=None, expiry=None, kind="dish"):
    return {"id": id_, "name": name, "location": location, "notes": notes, "kind": kind,
            "portions": portions if portions is not None else [{"n": 1, "status": "open"}],
            "expiry_date": expiry}


class TestFindDishes(unittest.TestCase):
    def test_matches_name_case_and_spaces(self):
        found = dishes.find_dishes([dish("a", "  Chickpea   Curry ")], "chickpea curry")
        self.assertEqual([d["id"] for d in found], ["a"])

    def test_matches_from_recipe_in_notes(self):
        found = dishes.find_dishes([dish("a", "Sauce", notes="From Chickpea curry")], "Chickpea curry")
        self.assertEqual([d["id"] for d in found], ["a"])

    def test_renamed_dish_still_matches_its_recipe(self):
        # The stock card's Rename keeps the old name at the front of the notes.
        found = dishes.find_dishes(
            [dish("a", "Curry for Sunday", notes="From Chickpea curry — less chilli")], "Chickpea curry")
        self.assertEqual([d["id"] for d in found], ["a"])

    def test_skips_other_places_and_empty(self):
        items = [
            dish("cupboard", "Chickpea curry", location="cupboard"),
            dish("gone", "Chickpea curry", portions=[{"n": 1, "status": "eaten"}]),
            dish("other", "Dal"),
        ]
        self.assertEqual(dishes.find_dishes(items, "Chickpea curry"), [])

    def test_oldest_expiry_first_with_open_count(self):
        items = [
            dish("late", "Dal", expiry="2027-03-01"),
            dish("soon", "Dal", location="fridge", expiry="2026-12-10",
                 portions=[{"n": 1, "status": "eaten"}, {"n": 2, "status": "open"}, {"n": 3, "status": "open"}]),
        ]
        found = dishes.find_dishes(items, "Dal")
        self.assertEqual([d["id"] for d in found], ["soon", "late"])
        self.assertEqual(found[0]["open_portions"], 2)

    def test_ingredients_match_too(self):
        found = dishes.find_dishes([dish("a", "Chickpea curry", kind="ingredient")], "Chickpea curry")
        self.assertEqual([d["id"] for d in found], ["a"])

    def test_pieces_in_one_box_are_servings(self):
        box = {**dish("a", "Muffins"), "amount": 10.0, "amount_unit": "each"}
        self.assertEqual(dishes.find_dishes([box], "Muffins")[0]["open_portions"], 10)
        self.assertTrue(dishes.counted_in_pieces(box))
        self.assertFalse(dishes.counted_in_pieces({**box, "amount": 1.0}))
        self.assertFalse(dishes.counted_in_pieces({**box, "amount": 500.0, "amount_unit": "g"}))

    def test_evies_food_is_only_for_her_recipes(self):
        hers = {**dish("e", "Mac & Cheese"), "category": "evie"}
        ours = dish("o", "Mac & Cheese")
        ids = lambda evie: [d["id"] for d in dishes.find_dishes([hers, ours], "Mac & Cheese", evie)]
        self.assertEqual(ids(False), ["o"])
        self.assertEqual(ids(True), ["e", "o"])
        self.assertTrue(dishes.is_evie_recipe({"tags": [{"name": "Evie"}]}))
        self.assertFalse(dishes.is_evie_recipe({"tags": [{"name": "Evie Friendly"}, {"name": "Adults"}]}))

    def test_blank_recipe(self):
        self.assertEqual(dishes.find_dishes([dish("a", "")], "  "), [])


if __name__ == "__main__":
    unittest.main()
