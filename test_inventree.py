#
# svc-inventory-inventree, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Tests of the InvenTree plugin against a stand-in for InvenTree.

It keeps parts, stock and orders, and answers in the shapes InvenTree 1.7 does -
which is what the plugin was run against by hand. Nothing here touches the network.
"""

import pytest

URL = "https://inventree.example.com"
STOCK = {"role": "stock", "url": URL, "token": "inv-token"}
BUY = {"role": "purchasing", "url": URL + "/web", "token": "inv-token"}

PARTS = {
    1: {"pk": 1, "IPN": "SCR-M3-8", "name": "M3x8 SHCS", "purchaseable": True, "active": True},
    2: {"pk": 2, "IPN": "IC-LM358", "name": "LM358 op amp", "purchaseable": True, "active": True},
    3: {"pk": 3, "IPN": "", "name": "Made here", "purchaseable": False, "active": True},
}


def _supplied(pk, part, supplier, name, sku, pack, maker=None, mpn=None, primary=False):
    return {
        "pk": pk,
        "part": part,
        "part_detail": PARTS[part],
        "supplier": supplier,
        "supplier_detail": {"pk": supplier, "name": name, "currency": "USD"},
        "manufacturer_detail": {"name": maker} if maker else None,
        "MPN": mpn,
        "SKU": sku,
        "pack_quantity_native": pack,
        "primary": primary,
    }


class InvenTree:
    """What InvenTree answers, and what it keeps."""

    audits = True  # its history is under /api/audit/ since 1.7

    def __init__(self):
        self.supplied = [
            _supplied(11, 1, 5, "McMaster-Carr", "91290A113", 100.0),
            _supplied(12, 2, 6, "DigiKey Electronics", "296-1014-1-ND", 1.0, "Texas Instruments", "LM358DR"),
            _supplied(13, 2, 7, "Mouser", "595-LM358DR", 1.0, "Texas Instruments", "LM358DR", True),
        ]
        self.breaks = {11: [(1, "9.500000"), (5, "8.250000")], 12: [(1, "0.450000"), (100, "0.210000")]}
        self.locations = [{"pk": 1, "name": "Garage", "pathstring": "Garage"}]
        self.locations += [{"pk": 2, "name": "Shelf A", "pathstring": "Garage/Shelf A"}]
        self.locations += [{"pk": 3, "name": "Shelf A", "pathstring": "Lab/Shelf A"}]
        self.stock = {
            1: {"pk": 1, "part": 1, "quantity": 40.0, "allocated": 5.0, "at": 2, "purchase_price": "0.090000"},
            2: {"pk": 2, "part": 1, "quantity": 30.0, "allocated": 0.0, "at": 3, "purchase_price": "0.110000"},
            3: {"pk": 3, "part": 2, "quantity": 12.0, "allocated": 0.0, "at": 2, "purchase_price": None},
        }
        self.history, self.orders, self.lines = [], {}, []
        self.quicker = 0
        self.refuse = None

    def __call__(self, method, url, query, body):
        assert url.startswith(URL + "/api/"), url
        path = url[len(URL) + 4 :]
        if self.refuse and self.refuse[0] == (method, path):
            return self.refuse[1]
        if method == "POST" and path == "/order/po-line/":
            self.lines.append(body)
            return 201, dict(body, pk=len(self.lines))
        kinds = {"/company/part/": self.supplier_parts, "/part/": self.parts, "/stock/": self.lots}
        kinds["/company/part/manufacturer/"] = lambda query: []
        kinds["/stock/location/"] = lambda query: self.locations
        kinds["/order/po/"] = lambda query: [o for o in self.orders.values() if query["search"] in o["description"]]
        kinds["/audit/" if self.audits else "/stock/track/"] = lambda query: self.history
        if method == "GET" and path in kinds:
            rows = kinds[path](query)
            start, size = int(query["offset"]), int(query["limit"])
            return 200, {"count": len(rows), "next": None, "results": rows[start : start + size]}
        if path == "/company/price-break/":
            said = self.breaks.get(int(query["part"]), [])
            rows = [{"quantity": q, "price": p, "price_currency": "USD"} for q, p in said]
            return 200, {"count": len(rows), "results": rows}
        if path == "/user/me/":
            return 200, {"pk": 1, "username": "buyer"}
        if path == "/stock/remove/":
            return self.remove(body)
        if path == "/order/po/":
            pk = len(self.orders) + 1
            self.orders[pk] = dict(body, pk=pk, reference="PO-%04d" % pk, status="pending", total_price=None)
            return 201, self.orders[pk]
        if path.startswith("/order/po/"):
            pk = int(path.split("/")[3])
            if method == "DELETE":
                return 204, self.orders.pop(pk) and None
            if path.endswith("/issue/"):
                self.orders[pk]["status"] = "placed"
                return 201, {}
            total = sum(float(ln["purchase_price"]) * ln["quantity"] for ln in self.lines if ln["order"] == pk)
            return 200, dict(self.orders[pk], total_price=total)
        return 404, {"detail": "Not found."}

    def supplier_parts(self, query):
        found = self.supplied
        if "MPN" in query:
            return [row for row in found if row["MPN"] == query["MPN"]]
        if "part" in query:
            return [row for row in found if row["part"] == int(query["part"])]
        return [row for row in found if query["search"].lower() in row["SKU"].lower()]

    def parts(self, query):
        if "IPN" in query:
            return [row for row in PARTS.values() if row["IPN"] == query["IPN"]]
        return [row for row in PARTS.values() if query["search"].lower() in row["name"].lower()]

    def lots(self, query):
        assert query["serialized"] == "false" and query["available"] == "true"
        places = {place["pk"]: place for place in self.locations}
        below = places[int(query["location"])]["pathstring"] if "location" in query else ""
        return [
            dict(row, purchase_price_currency="USD", location_detail=places[row["at"]])
            for row in self.stock.values()
            if row["part"] == int(query["part"]) and places[row["at"]]["pathstring"].startswith(below)
        ]

    def remove(self, body):
        for item in body["items"]:
            row = self.stock[item["pk"]]
            there = max(float(item["quantity"]) - self.quicker, 0)
            row["quantity"] -= there
            self.history.append({"notes": body["notes"], "deltas": {"removed": there, "quantity": row["quantity"]}})
        return 201, body


@pytest.fixture
def inventree(system):
    system.handle = InvenTree()
    return system.handle


def order(ask, parameters, quote):
    dry = ask("order", parameters, cartId=quote["cartId"], dryRun=True)
    return dry, ask("order", parameters, cartId=quote["cartId"], maxTotal=dry["total"], currency=dry["currency"])


@pytest.mark.parametrize(
    "vendor, sku, count, available",
    [
        ("mcmaster", "91290a113", 65, True),  # a supplier's SKU, whatever its case
        ("mcmaster", "91290A113", 66, False),  # 70 there, 5 of them for something else
        ("mcmaster", "91290A11", 1, False),  # and never a part of one
        ("Texas Instruments", "LM358DR", 12, True),  # a manufacturer's number
        ("Analog Devices", "LM358DR", 1, False),  # of that manufacturer
        ("inventree", "SCR-M3-8", 1, True),  # InvenTree's own number
        ("InvenTree", "lm358 op amp", 1, True),  # or name
        ("inventree", "91290A113", 1, False),
    ],
)
def test_avail(ask, inventree, vendor, sku, count, available):
    said = ask("avail", STOCK, vendor=vendor, sku=sku, count=count)
    assert said["available"] is available, said


@pytest.mark.usefixtures("pieces")
@pytest.mark.parametrize(
    "vendor, sku, count, there",
    [
        ("mcmaster", "91290A113", 66, 65),  # 70 there, 5 of them for something else
        ("mcmaster", "91290A113", 65, 65),  # enough
        ("inventree", "91290A113", 1, 0),  # not InvenTree's number for it
    ],
)
def test_too_few_are_said_how_many_there_are(ask, inventree, cart, vendor, sku, count, there):
    said = ask("avail", STOCK, vendor=vendor, sku=sku, count=count)
    assert (said["available"], said["pieces"]) == (count <= there, there), said
    if there:
        # And those can be had: the rest is the next supplier's.
        assert ask("quote", STOCK, cart=cart((vendor, sku, there, 1)))["price"] == 0


def test_a_location_holds_what_is_inside_it(ask, inventree):
    here = dict(STOCK, location="garage")
    assert ask("avail", here, vendor="inventree", sku="SCR-M3-8", count=35)["available"]
    assert not ask("avail", here, vendor="inventree", sku="SCR-M3-8", count=36)["available"]
    assert ask("avail", dict(STOCK, location="Lab/Shelf A"), vendor="inventree", sku="SCR-M3-8", count=30)["available"]
    with pytest.raises(RuntimeError, match="2 locations are called 'Shelf A': set 'location' to one's path"):
        ask("avail", dict(STOCK, location="Shelf A"), vendor="inventree", sku="SCR-M3-8", count=1)
    with pytest.raises(RuntimeError, match="no stock location 'Attic'"):
        ask("avail", dict(STOCK, location="Attic"), vendor="inventree", sku="SCR-M3-8", count=1)


def test_stock_is_free_until_its_cost_is_asked_for(ask, inventree, cart):
    of = cart(("mcmaster", "91290A113", 50, 100))
    assert ask("quote", STOCK, cart=of)["price"] == 0.0
    said = ask("quote", dict(STOCK, useCost=True), cart=of)
    assert said["price"] == pytest.approx(35 * 0.09 + 15 * 0.11) and said["currency"] == "USD"
    said = ask("quote", dict(STOCK, useCost=True), cart=cart(("inventree", "IC-LM358", 1, 1)))
    assert said["price"] is None and "no cost for IC-LM358" in said["message"]


@pytest.mark.parametrize("audits", [True, False])
def test_an_order_takes_it_out_of_stock_once(ask, inventree, cart, audits):
    inventree.audits = audits
    quote = ask("quote", STOCK, cart=cart(("mcmaster", "91290A113", 50, 100)))
    dry, done = order(ask, STOCK, quote)
    assert "35 of SCR-M3-8 from Garage/Shelf A, 15 of SCR-M3-8 from Lab/Shelf A" in dry["message"]
    assert [row["quantity"] for row in inventree.stock.values()] == [5, 15, 12]
    assert done["orderId"].split()[-1] in inventree.history[0]["notes"]
    with pytest.raises(RuntimeError, match="ordered already"):
        order(ask, STOCK, quote)


def test_what_somebody_else_took_first_is_said(ask, inventree, cart):
    quote = ask("quote", STOCK, cart=cart(("inventree", "SCR-M3-8", 10, 1)))
    inventree.quicker = 3
    with pytest.raises(RuntimeError, match="only 7 of 10 were still there and have been taken: look for PartCAD-"):
        order(ask, STOCK, quote)


def test_purchasing_is_a_draft_per_vendor(ask, inventree, cart):
    of = cart(("mcmaster", "91290A113", 430, 100), ("digikey", "296-1014-1-ND", 100, 1))
    quote = ask("quote", BUY, cart=of)
    assert quote["price"] == pytest.approx(5 * 8.25 + 100 * 0.21)  # packs of a hundred, at the breaks
    _, done = order(ask, BUY, quote)
    assert (done["orderId"], done["total"]) == ("PO-0001, PO-0002", 62.25)
    assert done["url"] == URL + "/web/purchasing/purchase-order/1"
    assert [o["status"] for o in inventree.orders.values()] == ["pending", "pending"]
    assert not any(line["auto_pricing"] or line["merge_items"] for line in inventree.lines)
    with pytest.raises(RuntimeError, match="ordered already, as PO-0001, PO-0002"):
        order(ask, BUY, quote)


def test_place_orders_issues_them(ask, inventree, cart):
    places = dict(BUY, placeOrders=True)
    _, done = order(ask, places, ask("quote", places, cart=cart(("inventree", "SCR-M3-8", 430, 1))))
    assert "placed" in done["message"] and inventree.orders[1]["status"] == "placed"


def test_a_vendor_without_a_price_is_not_free(ask, inventree, cart):
    quote = ask("quote", BUY, cart=cart(("mouser", "595-LM358DR", 1, 1)))
    assert quote["price"] is None and "no price for 595-LM358DR of Mouser" in quote["message"]
    # By the manufacturer's number either will do, and the one that has a price does.
    quote = ask("quote", BUY, cart=cart(("Texas Instruments", "LM358DR", 1, 1)))
    assert (quote["price"], quote["lines"][0]["supplier"]) == (0.45, "DigiKey Electronics")


def test_half_an_order_is_withdrawn(ask, inventree, cart, system):
    quote = ask("quote", BUY, cart=cart(("inventree", "SCR-M3-8", 100, 1)))
    inventree.refuse = ("POST", "/order/po-line/"), (400, {"quantity": ["Too many"]})
    with pytest.raises(RuntimeError, match="quantity: Too many"):
        order(ask, BUY, quote)
    assert inventree.orders == {} and [asked[0] for asked in system.wrote] == ["POST", "POST", "DELETE"]


def test_an_order_nobody_answered_is_not_sent_again(ask, inventree, cart, system):
    quote = ask("quote", BUY, cart=cart(("inventree", "SCR-M3-8", 100, 1)))
    inventree.refuse = ("POST", "/order/po/"), TimeoutError("timed out")
    with pytest.raises(RuntimeError, match="It may have been done all the same: look for PartCAD-"):
        order(ask, BUY, quote)
    assert len(system.wrote) == 1


def test_open(opened, inventree, system):
    assert opened(STOCK) == {"url": URL + "/web/stock/"}
    assert opened(BUY) == {"url": URL + "/web/purchasing/"}
    assert system.asked == []  # nobody has to be asked for that
    assert opened(STOCK, vendor="mcmaster", sku="91290A113") == {
        "url": URL + "/web/part/1",
        "message": "mcmaster 91290A113 is SCR-M3-8 in InvenTree",
    }
    said = opened(STOCK, vendor="mcmaster", sku="nope")
    assert said["url"] == URL + "/web/stock/" and "nope" in said["message"]


def test_open_wants_an_address_for_the_whole_and_a_token_for_a_part(opened, inventree):
    assert opened(dict(STOCK, token="")) == {"url": URL + "/web/stock/"}
    assert "pc login" in opened(dict(STOCK, token=""), vendor="mcmaster", sku="91290A113")["login"]
    assert "pc login" in opened(dict(STOCK, url=""))["login"]


def test_who_asks(ask, inventree, system):
    ask("avail", STOCK, vendor="inventree", sku="SCR-M3-8", count=1)
    assert {headers["Authorization"] for headers in system.headers} == {"Token inv-token"}
    system.handle = lambda *asked: (401, {"detail": "Invalid token."})
    with pytest.raises(RuntimeError, match=r"\(Invalid token.\): 'pc login //pub/svc/inventory/inventree:stock'"):
        ask("avail", STOCK, vendor="inventree", sku="SCR-M3-8", count=1)
    with pytest.raises(RuntimeError, match="'token' is not set"):
        ask("avail", dict(STOCK, token=""), vendor="inventree", sku="SCR-M3-8", count=1)


def test_login(ask, inventree, user):
    login = user(url="inventree.example.com/web/home", token="inv-token")
    said = ask("login", {"role": "stock"}, login=login)["result"]
    assert said["parameters"] == {"url": URL, "token": "inv-token"} and "buyer" in said["message"]
    assert login.asked[1] == (URL + "/web/settings/user", ["token"])


def test_a_login_with_something_else_is_a_new_one(ask, inventree, user):
    again = user(token="another")
    said = ask("login", STOCK, login=again)["result"]
    assert said["parameters"]["token"] == "another" and "Logged in" in said["message"]
    # And the same again is not.
    assert "Already" in ask("login", STOCK, login=user(url=URL + "/web", token="inv-token"))["result"]["message"]


def test_it_is_called_what_its_user_calls_it(ask, inventree):
    with pytest.raises(RuntimeError, match="'pc login //mine/stores:shelves'"):
        ask("avail", dict(STOCK, token=""), vendor="inventree", sku="x", count=1, plugin="//mine/stores:shelves")
