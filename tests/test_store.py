"""Store logic: building items, updating, completing, matching templates."""

import unittest

from tests.hastubs import fake_hass, load_module

store_mod = load_module("store")
const = load_module("const")


def make_store(language: str = "nl") -> "store_mod.FridgeStore":
    store = store_mod.FridgeStore(fake_hass(language))
    store._seed = store._read_seed()  # sync read of the bundled seed database
    return store


class TestBuildItem(unittest.TestCase):
    def test_defaults(self):
        store = make_store()
        item = store.build_item({"name": "Melk", "location": "fridge"})
        self.assertEqual(item["location"], "fridge")
        self.assertRegex(item["code"], r"^[A-Z]{2}\d{2}$")
        self.assertIn(item["kind"], ("ingredient", "dish"))

    def test_legacy_dutch_location_is_canonicalised(self):
        store = make_store()
        item = store.build_item({"name": "Soep", "location": "vriezer"})
        self.assertEqual(item["location"], "freezer")

    def test_legacy_dutch_kind_is_canonicalised(self):
        store = make_store()
        item = store.build_item({"name": "Soep", "kind": "gerecht"})
        self.assertEqual(item["kind"], "dish")

    def test_invalid_location_falls_back_to_default(self):
        store = make_store()
        item = store.build_item({"name": "X", "location": "garage"})
        self.assertEqual(item["location"], const.DEFAULT_LOCATION)

    def test_unknown_name_localised(self):
        self.assertEqual(make_store("nl").build_item({})["name"], "Onbekend")
        self.assertEqual(make_store("en").build_item({})["name"], "Unknown")

    def test_template_shelf_life_sets_expiry(self):
        store = make_store()
        item = store.build_item(
            {"name": "gekookte rijst", "location": "fridge",
             "added_date": "2026-07-01"}
        )
        # Seed: cooked rice keeps 3 days in the fridge.
        self.assertEqual(item["template_id"], "rijst-gekookt")
        self.assertEqual(item["expiry_date"], "2026-07-04")
        self.assertEqual(item["expiry_source"], "template")


class TestUpdateItem(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.item = self.store.add_item(
            self.store.build_item({"name": "Kaas", "location": "fridge"})
        )

    def test_legacy_location_value_is_accepted(self):
        updated = self.store.update_item(self.item["id"], {"location": "buiten"})
        self.assertEqual(updated["location"], "pantry")

    def test_invalid_enum_values_are_ignored(self):
        updated = self.store.update_item(
            self.item["id"], {"location": "garage", "kind": "snack"}
        )
        self.assertEqual(updated["location"], "fridge")
        self.assertIn(updated["kind"], ("ingredient", "dish"))

    def test_unknown_fields_are_ignored(self):
        updated = self.store.update_item(self.item["id"], {"id": "hacked", "name": "Brie"})
        self.assertEqual(updated["id"], self.item["id"])
        self.assertEqual(updated["name"], "Brie")


class TestCompleteRestore(unittest.TestCase):
    def test_roundtrip_keeps_id_and_code(self):
        store = make_store()
        item = store.add_item(store.build_item({"name": "Soep", "location": "freezer"}))
        event = store.complete_item(item["id"], "eaten", by="u1", by_name="Max")
        self.assertNotIn(item["id"], store.items)
        self.assertEqual(event["item"]["code"], item["code"])
        self.assertEqual(event["by_name"], "Max")

        restored = store.restore_item(event["id"])
        self.assertEqual(restored["id"], item["id"])
        self.assertEqual(restored["code"], item["code"])
        self.assertEqual(len(store.history), 0)

    def test_history_is_capped(self):
        store = make_store()
        for i in range(const.MAX_HISTORY + 25):
            item = store.add_item(store.build_item({"name": f"i{i}"}))
            store.complete_item(item["id"], "tossed")
        self.assertEqual(len(store.history), const.MAX_HISTORY)


class TestMatchTemplate(unittest.TestCase):
    def setUp(self):
        self.store = make_store()

    def test_exact_and_alias_match(self):
        self.assertEqual(self.store.match_template("gekookte rijst")["id"], "rijst-gekookt")

    def test_loose_overlap_is_rejected(self):
        # "pizza" must not be guessed as some cheese template (historic bug).
        match = self.store.match_template("pizza quattro formaggi")
        if match is not None:
            self.assertIn("pizza", match["name"].lower())

    def test_negation_excludes_templates(self):
        match = self.store.match_template("macaroni zonder vlees")
        if match is not None:
            self.assertNotIn("vlees", match["name"].lower())

    def test_empty_query(self):
        self.assertIsNone(self.store.match_template(""))
        self.assertIsNone(self.store.match_template("   "))


class TestProductTitleMatching(unittest.TestCase):
    """Shop product titles carry brand and marketing words around the food name."""

    def setUp(self):
        self.store = make_store("en")
        for name, aliases, life in (
            ("Red onion", ["red onions"], {"fridge": 30, "freezer": 180, "pantry": 30}),
            ("Spring onions", ["salad onions"], {"fridge": 7, "freezer": 90, "pantry": None}),
            ("Firm tofu", ["tofu"], {"fridge": 4, "freezer": 150, "pantry": None}),
            ("Silken tofu", [], {"fridge": 3, "freezer": None, "pantry": None}),
            ("Blueberries", [], {"fridge": 7, "freezer": 300, "pantry": None}),
            ("Frozen peas", [], {"fridge": None, "freezer": 365, "pantry": None}),
        ):
            self.store.upsert_user_template(
                {"name": name, "aliases": aliases, "shelf_life": life}
            )

    def _name(self, query):
        match = self.store.match_template(query)
        return match["name"] if match else None

    def test_name_inside_product_title(self):
        self.assertEqual(self._name("M&S Organic Red Onions"), "Red onion")
        self.assertEqual(self._name("Dragonfly Gluten Free Organic Super Firm Fresh Tofu"), "Firm tofu")

    def test_most_specific_name_wins(self):
        # "tofu" (an alias of Firm tofu) is also inside this title, but
        # "silken tofu" is the longer, more specific match.
        self.assertEqual(self._name("Clearspring Organic Japanese Silken & Smooth Tofu"), "Silken tofu")
        self.assertEqual(self._name("M&S Organic Salad Onions"), "Spring onions")

    def test_plurals_are_folded(self):
        self.assertEqual(self._name("Ocado Organic Frozen Pea"), "Frozen peas")

    def test_unrelated_title_still_unmatched(self):
        self.assertIsNone(self._name("Cheeky Panda Bamboo Toilet Paper"))

    def test_exact_name_still_preferred(self):
        self.assertEqual(self._name("tofu"), "Firm tofu")


class TestAutoLocation(unittest.TestCase):
    def setUp(self):
        self.store = make_store("en")

    def test_natural_location(self):
        nat = self.store.natural_location
        self.assertEqual(nat({"shelf_life": {"fridge": 30, "pantry": 30}}), "cupboard")
        self.assertEqual(nat({"shelf_life": {"fridge": 7, "pantry": 4}}), "fridge")
        self.assertEqual(nat({"shelf_life": {"fridge": 4, "pantry": None}}), "fridge")
        self.assertEqual(nat({"shelf_life": {"freezer": 365}}), "freezer")
        self.assertEqual(nat(None), const.DEFAULT_LOCATION)

    def test_build_item_with_auto_location(self):
        tpl = self.store.upsert_user_template(
            {"name": "Sweet potatoes", "shelf_life": {"fridge": None, "freezer": 300, "pantry": 21}}
        )
        item = self.store.build_item({"name": "Ocado Organic Sweet Potatoes", "location": "auto"})
        self.assertEqual(item["location"], "cupboard")
        self.assertEqual(item["template_id"], tpl["id"])
        self.assertIsNotNone(item["expiry_date"])

    def test_matched_template_names_the_item(self):
        self.store.upsert_user_template({"name": "Butter beans", "shelf_life": {"pantry": 365}})
        item = self.store.build_item(
            {"contents": "Biona Organic Butter Beans in Water", "location": "auto"}
        )
        self.assertEqual(item["name"], "Butter beans")
        self.assertEqual(item["contents"], "Biona Organic Butter Beans in Water")
        # An explicit name still wins, and unmatched text names the item itself.
        named = self.store.build_item({"name": "Beans for chilli", "contents": "Butter beans"})
        self.assertEqual(named["name"], "Beans for chilli")
        unknown = self.store.build_item({"contents": "Something unknown xyz"})
        self.assertEqual(unknown["name"], "Something unknown xyz")

    def test_auto_without_template_falls_back(self):
        item = self.store.build_item({"name": "Something unknown xyz", "location": "auto"})
        self.assertEqual(item["location"], const.DEFAULT_LOCATION)


class TestCupboard(unittest.TestCase):
    """The cupboard is the everyday room-temperature spot; the pantry is overflow."""

    def setUp(self):
        self.store = make_store("en")
        self.tpl = self.store.upsert_user_template(
            {"name": "Chickpeas", "shelf_life": {"fridge": 3, "freezer": 180, "pantry": 365}}
        )

    def test_cupboard_uses_room_temperature_shelf_life(self):
        self.assertEqual(self.store.shelf_life_days(self.tpl, "cupboard"), 365)
        self.assertEqual(self.store.shelf_life_days(self.tpl, "pantry"), 365)
        self.assertEqual(self.store.shelf_life_days(self.tpl, "fridge"), 3)

    def test_items_in_cupboard_and_pantry_get_the_same_expiry(self):
        a = self.store.build_item({"name": "Chickpeas", "location": "cupboard", "added_date": "2026-11-01"})
        b = self.store.build_item({"name": "Chickpeas", "location": "pantry", "added_date": "2026-11-01"})
        self.assertEqual(a["location"], "cupboard")
        self.assertEqual(a["expiry_date"], b["expiry_date"])

    def test_auto_never_picks_the_pantry(self):
        item = self.store.build_item({"name": "Chickpeas", "location": "auto"})
        self.assertEqual(item["location"], "cupboard")

    def test_default_location_is_fridge(self):
        self.assertEqual(const.DEFAULT_LOCATION, "fridge")
        self.assertEqual(const.LOCATIONS, ["cupboard", "fridge", "freezer", "pantry"])

    def test_shelf_life_keys_exclude_cupboard(self):
        self.assertNotIn("cupboard", const.SHELF_LIFE_KEYS)
        self.assertEqual(const.shelf_life_key("cupboard"), "pantry")


class TestUserTemplates(unittest.TestCase):
    def test_new_template_never_overwrites_builtin(self):
        store = make_store()
        tpl = store.upsert_user_template({"name": "Ui"})  # collides with seed id "ui"
        self.assertNotEqual(tpl["id"], "ui")
        self.assertIn("ui", store._seed)

    def test_explicit_id_overrides_builtin(self):
        store = make_store()
        tpl = store.upsert_user_template({"id": "ui", "name": "Rode ui"})
        self.assertEqual(tpl["id"], "ui")
        self.assertEqual(store.get_template("ui")["name"], "Rode ui")

    def test_legacy_category_is_canonicalised(self):
        store = make_store()
        tpl = store.upsert_user_template({"name": "Testje", "category": "zuivel"})
        self.assertEqual(tpl["category"], "dairy")


if __name__ == "__main__":
    unittest.main()


class TestShoppingStockByName(unittest.TestCase):
    def test_molasses_meets_mealies_molass(self):
        # Mealie singularises "pomegranate molasses" to "pomegranate molass";
        # a jar with no template is still found by its product name.
        store = make_store("en")
        item = store.build_item({"name": "Epicure Pomegranate Molasses", "location": "cupboard"})
        item["template_id"] = None
        store.items[item["id"]] = item
        [group] = store.stock_check([{"food": "pomegranate molass", "quantity": 1, "unit": "tablespoon"}])
        self.assertTrue(group["in_stock"])
        self.assertEqual(group["found"], ["Epicure Pomegranate Molasses"])

    def test_stem_keeps_double_s_words(self):
        self.assertEqual(store_mod._stem("molasses"), "molass")
        self.assertEqual(store_mod._stem("glasses"), "glass")
        self.assertEqual(store_mod._stem("cress"), "cress")
        self.assertEqual(store_mod._stem("onions"), "onion")


class TestSpellings(unittest.TestCase):
    def test_us_and_uk_spellings_meet(self):
        store = make_store("en")
        store.upsert_user_template({"id": "vegan-yoghurt", "name": "Vegan yoghurt",
                                    "aliases": ["soya yoghurt"], "category": "dairy"})
        for food in ("soy yogurt", "vegan yogurt", "soya yoghurt", "Vegan Yoghurts"):
            tpl = store.match_ingredient(food)
            self.assertIsNotNone(tpl, food)
            self.assertEqual(tpl["id"], "vegan-yoghurt", food)

    def test_chilli_spellings(self):
        for word in ("chilli", "chillies", "chili", "chilies", "chile"):
            self.assertEqual(store_mod._stem(word), "chilli", word)

    def test_soy_sauce_still_soy_sauce(self):
        store = make_store("en")
        store.upsert_user_template({"id": "soy-sauce", "name": "Soy sauce", "category": "sauces_spices"})
        self.assertEqual(store.match_ingredient("soya sauce")["id"], "soy-sauce")
        self.assertEqual(store.match_ingredient("soy sauce")["id"], "soy-sauce")


class TestReservedFor(unittest.TestCase):
    def test_reserved_amounts_say_which_meal_holds_them(self):
        store = make_store("en")
        tpl = store.upsert_user_template({"id": "test-lentils", "name": "Test lentils",
                                          "amount_unit": "g", "category": "pantry"})
        item = store.build_item({"name": "Test lentils", "template_id": tpl["id"], "location": "cupboard",
                                 "amount": 600, "amount_unit": "g"})
        store.items[item["id"]] = item
        lines = [
            {"food": "test lentils", "quantity": 200, "unit": "g", "reserved": True, "slot": "Friday Dinner"},
            {"food": "test lentils", "quantity": 150, "unit": "g", "reserved": True, "slot": "Saturday Lunch"},
            {"food": "test lentils", "quantity": 50, "unit": "g", "reserved": True, "slot": "Saturday Lunch"},
            {"food": "test lentils", "quantity": 300, "unit": "g", "source": "Dal · Sun"},
        ]
        [group] = store.stock_check(lines)
        self.assertEqual(group["stock"], 600)
        self.assertEqual(group["reserved"], 400)
        self.assertEqual(group["reserved_for"], [{"slot": "Friday Dinner", "amount": 200},
                                                 {"slot": "Saturday Lunch", "amount": 200}])
        self.assertEqual(group["have"], 200)
        self.assertEqual(group["short"], 100)

    def test_nothing_reserved(self):
        store = make_store("en")
        [group] = store.stock_check([{"food": "pomegranate molass", "quantity": 1, "unit": "tablespoon"}])
        self.assertEqual(group["reserved_for"], [])
