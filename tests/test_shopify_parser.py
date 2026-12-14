"""Shopify packing slip parser testleri (sentetik metin, gerçek müşteri verisi yok).

python3 -m unittest tests.test_shopify_parser
"""
import unittest

from core.shopify_parser import ShopifyParser

# pypdf sırası: alanlar, sonra adet
PYPDF_TEXT = """ORNAMENT VILLAGE Order #2001
December 12, 2026
SHIP TO
Jane Doe
1 Test St
Testville NY 10001
United States
+15550000000
BILL TO
Jane Doe
1 Test St
Testville NY 10001
United States
ITEMS QUANTITY
Espresso Personalized Christmas Ornament
CRMC0001
Name: Mom's Brew
Year: 2026
1 of 1
Brown Tabby Cat Personalized Christmas Ornament, Meowy
Christmas
CRMC0002
Name: To ~ Shirley
Year: 2026
3 of 3
Squirrel Couple Personalized Heart Ornament
CRMC0003
First name: Ryan
Second name: Kylee
Year: 2026
GIFT BOX: YES
1 of 1
Thank you for shopping with us!
Ornament Village
hello@example.com
ORNAMENT VILLAGE Order #2002
December 11, 2026
SHIP TO
John Roe
2 Test Ave
Testtown IL 60000
United States
ITEMS QUANTITY
Letter a Personalized Initial Ornament
CRMC0004
Name: Allison
Year: 2026
1 of 1
Thank you for shopping with us!
"""

# pdfplumber sırası: adet SKU'dan hemen sonra ya da aynı satırda, alanlar sonra
PLUMBER_TEXT = """ORNAMENT VILLAGE Order #2001
December 12, 2026
SHIP TO BILL TO
Jane Doe Jane Doe
ITEMS QUANTITY
Espresso Personalized Christmas Ornament
CRMC0001
1 of 1
Name: Mom's Brew
Year: 2026
Brown Tabby Cat Personalized Christmas Ornament, Meowy
Christmas
CRMC0002 3 of 3
Name: To ~ Shirley
Year: 2026
Squirrel Couple Personalized Heart Ornament
CRMC0003
1 of 1
First name: Ryan
Second name: Kylee
Year: 2026
GIFT BOX: YES
Thank you for shopping with us!
"""


def _key(o):
    return (o["order_item_id"], o["sku"], o["qty"], o["name"], o.get("name2", ""),
            o["year"], o["gift_box"])


class ShopifyParserTest(unittest.TestCase):
    def parse(self, text):
        return ShopifyParser.__new__(ShopifyParser).parse_text(text)

    def test_items_and_fields(self):
        orders, warns = self.parse(PYPDF_TEXT)
        self.assertEqual(warns, [])
        self.assertEqual([_key(o) for o in orders], [
            ("SHOP-2001-1", "CRMC0001", 1, "Mom's Brew", "", "2026", False),
            ("SHOP-2001-2", "CRMC0002", 3, "To ~ Shirley", "", "2026", False),
            ("SHOP-2001-3", "CRMC0003", 1, "Ryan", "Kylee", "2026", True),
            ("SHOP-2002-1", "CRMC0004", 1, "Allison", "", "2026", False),
        ])
        o = orders[0]
        self.assertEqual(o["order_id"], "SHOP-2001")
        self.assertEqual(o["platform"], "shopify")
        self.assertEqual(o["order_date"], "2026-12-12")
        self.assertEqual(o["ship_name"], "Jane Doe")
        self.assertEqual(o["ship_address"], "1 Test St, Testville NY 10001, United States")
        self.assertEqual(orders[1]["product_title"],
                         "Brown Tabby Cat Personalized Christmas Ornament, Meowy Christmas")
        self.assertEqual(o["font_option"], "")  # SKUFonts'tan atanır

    def test_column_order_independent(self):
        a, _ = self.parse(PYPDF_TEXT)
        b, warns = self.parse(PLUMBER_TEXT)
        self.assertEqual(warns, [])
        self.assertEqual([_key(o) for o in b], [_key(o) for o in a[:3]])

    def test_missing_qty_and_name_warn(self):
        text = "Order #3001\nITEMS QUANTITY\nSome Ornament\nCRMC0009\nYear: 2026\nThank you for shopping with us!"
        orders, warns = self.parse(text)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["qty"], 1)
        self.assertEqual(len(warns), 2)

    def test_not_shopify(self):
        orders, warns = self.parse("random text without orders")
        self.assertEqual(orders, [])
        self.assertTrue(warns)


if __name__ == "__main__":
    unittest.main()
