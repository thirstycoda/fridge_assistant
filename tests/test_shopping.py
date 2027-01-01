"""shopping_need: the shopping list card's Need, worked out for automations."""

from datetime import datetime, timezone
import json
import unittest

from tests.hastubs import load_module

shopping = load_module("shopping")


def meal(id_, day, name, type_="dinner"):
    return {"mealplan_id": id_, "mealplan_date": day, "entry_type": type_, "title": None,
            "description": None, "recipe": {"name": name, "slug": name.lower()}}


def dish(name, portions=1, notes=""):
    return {"kind": "dish", "location": "freezer", "name": name, "notes": notes,
            "portions": [{"n": n, "status": "open"} for n in range(portions)]}


def group(**kw):
    return {"key": "t:x", "name": "Pepper", "tracked": True, "unit": "each", "need": 2, "short": 0,
            "stock": 2, "in_stock": True, "other": {}, "sources": [{"source": "Curry"}], **kw}


class TestNotes(unittest.TestCase):
    def read(self, text):
        return [(i["quantity"], i["unit"], i["food"]) for i in shopping.note_items({"description": text})]

    def test_reads_ingredient_lines(self):
        self.assertEqual(
            self.read("30 g oats\n- ½ banana\n1 ½ tbsp peanut butter\n1/4 tsp cumin\nBlueberries\nhalf an avocado"),
            [(30, "g", "oats"), (0.5, "", "banana"), (1.5, "tbsp", "peanut butter"),
             (0.25, "tsp", "cumin"), (1, "", "Blueberries"), (0.5, "", "avocado")])

    def test_skips_dishes_and_titles(self):
        self.assertEqual(self.read("Pumpkin and walnut porridge\nRed pepper sauce pasta"), [])
        self.assertEqual(shopping.note_items({"title": "Avocado", "description": None}), [])


class TestFrozen(unittest.TestCase):
    def test_one_portion_goes_to_the_first_meal(self):
        plan = [meal(2, "2027-01-04", "Dal"), meal(1, "2027-01-02", "Dal")]
        self.assertEqual(shopping.frozen_meals(plan, {}, [dish("dal")], "2027-01-01"), {"1"})

    def test_choices_win(self):
        plan = [meal(1, "2027-01-02", "Dal"), meal(2, "2027-01-04", "Dal"), meal(3, "2027-01-05", "Pie")]
        records = {"2": {"source": "freezer"}, "3": {"source": "freezer"}}
        self.assertEqual(shopping.frozen_meals(plan, records, [dish("Dal")], "2027-01-01"), {"2", "3"})
        self.assertEqual(shopping.frozen_meals(plan[:1], {"1": {"source": "fresh"}}, [dish("Dal")], "2027-01-01"), set())

    def test_ingredient_kind_and_pieces(self):
        plan = [meal(1, "2027-01-02", "Dal"), meal(2, "2027-01-04", "Dal"), meal(3, "2027-01-05", "Dal")]
        box = {**dish("Dal"), "kind": "ingredient", "amount": 2.0, "amount_unit": "each"}
        self.assertEqual(shopping.frozen_meals(plan, {}, [box], "2027-01-01"), {"1", "2"})

    def test_evies_food_is_not_the_familys_meal(self):
        box = {**dish("Mac"), "category": "evie"}
        ours, hers = meal(1, "2027-01-02", "Mac"), meal(2, "2027-01-03", "Mac")
        hers["recipe"]["tags"] = [{"name": "Evie"}]
        self.assertEqual(shopping.frozen_meals([ours, hers], {}, [box], "2027-01-01"), {"2"})


class TestLines(unittest.TestCase):
    def test_reserved_done_and_ignored(self):
        recipes = {"dal": {"name": "Dal", "ingredients": [
            {"food": {"name": "Lentils"}, "quantity": 200, "unit": {"name": "gram"}},
            {"food": {"name": "water"}, "quantity": 1, "unit": None}, {"food": None, "note": "?"}]}}
        plan = [meal(1, "2027-01-01", "Dal"), meal(2, "2027-01-02", "Dal"), meal(3, "2027-01-03", "Dal")]
        lines = shopping.plan_lines(plan, recipes, {"3": {"done": {"at": "x"}}}, set(), "2027-01-02", {"water"})
        self.assertEqual([(x["food"], x["unit"], x.get("reserved"), x.get("slot")) for x in lines],
                         [("lentils", "gram", True, "Friday Dinner"), ("lentils", "gram", None, None)])


class TestNeed(unittest.TestCase):
    def test_missing_text(self):
        for want, g in (
            ("", group()),
            ("1", group(short=1)),
            ("1.25 kg", group(unit="g", need=1250, short=1250, stock=0, in_stock=False)),
            ("2 cans", group(need=0, other={"can": 2}, stock=0, in_stock=False)),
            ("", group(need=0, other={"can": 2}, stock=1)),
            ("some", group(need=0, stock=0, in_stock=False)),
            ("to taste", group(tracked=False, unit=None, need=0, stock=None, in_stock=False)),
            ("", group(tracked=False, unit=None, need=0, stock=None)),
        ):
            self.assertEqual(shopping.missing_text(g), want)

    def test_added_mark_lapses_once_delivery_is_put_away(self):
        groups = [group(short=1)]
        marks = {"t:x": {"state": "added", "at": "2027-01-05T10:00:00+00:00"}}
        out = shopping.split_need(groups, marks, None)
        self.assertEqual((len(out["need"]), len(out["added"])), (0, 1))
        out = shopping.split_need(groups, marks, datetime(2027, 1, 6, tzinfo=timezone.utc))
        self.assertEqual((len(out["need"]), len(out["added"])), (1, 0))

    def test_skipped_is_not_needed_until_the_next_shop(self):
        marks = {"t:x": {"state": "skip", "at": "2027-01-05T10:00:00+00:00"}}
        groups = [group(short=1, have=1)]
        out = shopping.split_need(groups, marks, None)
        self.assertEqual((out["need"], out["added"]), ([], []))
        out = shopping.split_need(groups, marks, datetime(2027, 1, 6, tzinfo=timezone.utc))
        self.assertEqual(len(out["need"]), 1)

    def test_records_prefer_done(self):
        lines = [{"description": json.dumps({"mealplan_id": 1, **x})} for x in ({}, {"done": {"at": "x"}}, {})]
        self.assertTrue(shopping.plan_records([*lines, {"description": "x"}])["1"]["done"])


if __name__ == "__main__":
    unittest.main()
