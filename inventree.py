#
# svc-inventory-inventree, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""InvenTree as two PartCAD suppliers: the stock it keeps, and the vendors it buys from.

One script serves both of the package's providers, 'stock' and 'purchasing',
told apart by their 'role'. What the two answer is PartCAD's to say, with
'partcad_inventory' - its toolkit for inventory systems, in the globals of every
plugin it runs - and what this says is how InvenTree is asked, over its REST API (https://docs.inventree.org,
"API"), with a token of the user's own.

A part is found by a supplier part (the vendor is one of InvenTree's suppliers
and the SKU is its), by a manufacturer part (the vendor is a manufacturer and
the SKU its MPN), or, with 'inventree' as the vendor, by its IPN or its name.
Whichever it was found by, all of the stock of that part counts: InvenTree's
part is what is interchangeable, whoever a lot of it came from.

    GET  /api/company/part/               supplier parts, by SKU or MPN
    GET  /api/company/part/manufacturer/  manufacturer parts, by MPN
    GET  /api/part/                       parts, by IPN or name
    GET  /api/company/price-break/        what a supplier part costs
    GET  /api/stock/                      what is there, and free
    GET  /api/audit/                      what was taken before: /api/stock/track/ until 1.7
    POST /api/stock/remove/               an order from stock
    POST /api/order/po/, /api/order/po-line/, /api/order/po/<id>/issue/
"""

from datetime import timedelta

i = partcad_inventory  # noqa: F821 - PartCAD's, in every plugin's globals

# InvenTree's status for stock with nothing wrong with it. A status of one's own
# answers to the one it stands for. "Attention needed", "Damaged" and "Returned"
# are in stock to InvenTree too, and not for a script to take.
OK = 10
# What its stock history calls "removed by hand".
REMOVED = 12
# How many of a list are asked for at once.
PAGE = 250


class InvenTree(i.Inventory):
    NAME = "inventree"
    TITLE = "InvenTree"
    URL = "https://inventree.org"
    # The names InvenTree's own Python client reads.
    CREDENTIALS = {"url": "INVENTREE_API_HOST", "token": "INVENTREE_API_TOKEN"}
    PAGES = ("api", "web")
    LOGIN_PAGE = "https://docs.inventree.org/en/stable/api/"
    LOGIN_INSTRUCTIONS = (
        "InvenTree takes an API token of your own: in its web interface, open your account's settings > Security > "
        "Access Tokens and make one. With a password, GET <url>/api/user/me/token/ (HTTP Basic) answers one too. "
        "'url' is where you open InvenTree, such as https://inventree.example.com."
    )
    TAKE = ("to take out of InvenTree's stock", "taken out of InvenTree's stock")

    def headers(self):
        return {"Authorization": "Token %s" % self.said["token"]}

    def all(self, path, what, **query):
        """Every row of a list, page by page."""
        rows = []
        while True:
            page = self.read(path, what, dict(query, limit=PAGE, offset=len(rows)))
            rows += page.get("results") or []
            if not page.get("results") or len(rows) >= int(page.get("count") or 0):
                return rows

    # -- where a person sees it --

    def home(self):
        """What is on the shelves, or who it is bought from. Nothing while there is no address."""
        return self.base and "%s/web/%s/" % (self.base, "purchasing" if self.role == i.PURCHASING else "stock")

    # -- which part it is --

    def item_of(self, part):
        return i.Item(
            part["pk"],
            part.get("IPN") or part.get("name"),
            part.get("name"),
            "%s/web/part/%s" % (self.base, part["pk"]),
            purchaseable=part.get("purchaseable", True) and part.get("active", True),
        )

    def supplier_parts(self, line, **query):
        """The supplier parts a line names, by the supplier's SKU, else by the manufacturer's part number."""
        details = dict(part_detail="true", supplier_detail="true", manufacturer_detail="true", **query)
        what = "the supplier parts of %s" % line.sku
        # 'SKU' matches one case only, so it is searched for and compared here.
        rows = [
            row
            for row in self.all("/api/company/part/", what, search=line.sku, **details)
            if i.same_number(row.get("SKU"), line.sku)
            and i.same_maker(line.vendor, (row.get("supplier_detail") or {}).get("name"))
        ]
        if rows:
            return rows
        return [
            row
            for row in self.all("/api/company/part/", what, MPN=line.sku, **details)
            if i.same_maker(line.vendor, (row.get("manufacturer_detail") or {}).get("name"))
        ]

    def own_parts(self, line):
        what = "part %s" % line.sku
        rows = self.all("/api/part/", what, IPN=line.sku)
        if not rows:
            rows = [
                row for row in self.all("/api/part/", what, search=line.sku) if i.same_number(row.get("name"), line.sku)
            ]
        return [self.item_of(row) for row in rows]

    def find_items(self, line):
        if self.is_own(line.vendor):
            return self.own_parts(line)
        rows = self.supplier_parts(line)
        if not rows:
            # A manufacturer's part nobody is named to sell is still on the shelf.
            rows = [
                row
                for row in self.all(
                    "/api/company/part/manufacturer/",
                    "the manufacturer parts of %s" % line.sku,
                    search=line.sku,
                    part_detail="true",
                    manufacturer_detail="true",
                )
                if i.same_number(row.get("MPN"), line.sku)
                and i.same_maker(line.vendor, (row.get("manufacturer_detail") or {}).get("name"))
            ]
        return list({row["part"]: self.item_of(row["part_detail"]) for row in rows}.values())

    # -- stock --

    def where(self):
        """The stock location 'location' names, by its path, name or number; None for anywhere."""
        if not self.location:
            return None
        rows = self.all("/api/stock/location/", "location '%s'" % self.location)
        for key in ("pathstring", "name", "pk"):
            found = [row for row in rows if i.same_number(row.get(key), self.location)]
            if len(found) == 1:
                return found[0]["pk"]
            if found:
                raise i.SiteError(
                    "inventree: %d locations are called '%s': set 'location' to one's path, such as '%s'"
                    % (len(found), self.location, found[0].get("pathstring"))
                )
        raise i.SiteError("inventree: InvenTree has no stock location '%s'" % self.location)

    def lots(self, item):
        query = {
            "part": item.id,
            "include_variants": "false",
            "in_stock": "true",
            "available": "true",
            "expired": "false",
            # One with a serial number is a particular one, and which is not a thing to guess.
            "serialized": "false",
            "status": OK,
            "location_detail": "true",
        }
        where = self.where()
        if where is not None:
            query.update(location=where, cascade="true")
        rows = self.all("/api/stock/", "the stock of %s" % item.number, **query)
        # What expires first goes first, then what came first.
        rows.sort(key=lambda row: (row.get("expiry_date") or "9999", row["pk"]))
        return [
            i.Lot(
                row["pk"],
                (i.decimal(row.get("quantity")) or 0) - (i.decimal(row.get("allocated")) or 0),
                row.get("purchase_price"),
                row.get("purchase_price_currency"),
                (row.get("location_detail") or {}).get("pathstring") or "no location",
            )
            for row in rows
        ]

    def take(self, picks, marker):
        taken = {}
        for pick in picks:
            for lot, quantity in pick.taken:
                taken[lot.id] = taken.get(lot.id, 0) + quantity
        self.write(
            "POST",
            "/api/stock/remove/",
            "taking stock",
            {
                "items": [{"pk": pk, "quantity": i.plain(quantity)} for pk, quantity in taken.items()],
                "notes": "%s: taken by 'pc supply order'" % marker,
            },
        )
        # InvenTree takes what there is when somebody else was quicker, and calls it done.
        wanted = sum(taken.values())
        history = self.tracked(marker)
        removed = sum(i.decimal((row.get("deltas") or {}).get("removed")) or 0 for row in history)
        if not history:
            i.warn("inventree: this account cannot read the stock history, so nothing says that all of it was there")
        elif removed < wanted:
            raise i.SiteError(
                "inventree: only %s of %s were still there and have been taken: look for %s in the stock history"
                % (i.plain(removed), i.plain(wanted), marker)
            )
        first = picks[0].item
        return [i.Placed("stock removal %s" % marker, url="%s/stock" % first.url)]

    def tracked(self, marker):
        """The entries of the stock history with this marker in their notes."""
        what = "the stock history"
        try:
            # Its search passes the notes over, so what was removed since the quote is read through.
            rows = self.all(
                "/api/audit/",
                what,
                model_type="stock.stockitem",
                event_type=REMOVED,
                # A day early, for a server whose day is not UTC's.
                min_date=(self.quoted - timedelta(days=1)).strftime("%Y-%m-%d"),
            )
        except i.NotFound:
            # Before InvenTree 1.7 (API 566).
            rows = self.all("/api/stock/track/", what, search=marker)
        return [row for row in rows if marker in str(row.get("notes") or "")]

    # -- purchasing --

    def offers(self, line):
        active = {"active": "true", "supplier_active": "true", "part_active": "true"}
        if self.is_own(line.vendor):
            details = dict(part_detail="true", supplier_detail="true", manufacturer_detail="true", **active)
            rows = [
                row
                for item in self.own_parts(line)
                for row in self.all("/api/company/part/", "who sells %s" % item.number, part=item.id, **details)
            ]
        else:
            rows = self.supplier_parts(line, **active)
        found = []
        for row in rows:
            item = self.item_of(row["part_detail"])
            if not item.extra["purchaseable"]:
                continue
            supplier = row.get("supplier_detail") or {}
            breaks = self.all("/api/company/price-break/", "the prices of %s" % row["SKU"], part=row["pk"])
            currencies = {b.get("price_currency") for b in breaks if b.get("price_currency")}
            if len(currencies) > 1:
                raise i.SiteError(
                    "inventree: the price breaks of %s are in %s" % (row["SKU"], " and ".join(sorted(currencies)))
                )
            found.append(
                i.Offer(
                    row["pk"],
                    item,
                    row["supplier"],
                    supplier.get("name") or row["supplier"],
                    row["SKU"],
                    pack=row.get("pack_quantity_native"),
                    breaks=[(b.get("quantity"), b.get("price")) for b in breaks],
                    currency=next(iter(currencies), None) or supplier.get("currency"),
                    preferred=row.get("primary"),
                )
            )
        return found

    def draft(self, vendor_id, buys, marker):
        order = self.write(
            "POST",
            "/api/order/po/",
            "a purchase order to %s" % buys[0].offer.vendor,
            {
                "supplier": vendor_id,
                "description": "%s: ordered with 'pc supply order'" % marker,
                "order_currency": buys[0].offer.currency or "",
            },
        )
        path = "/api/order/po/%s/" % order["pk"]
        try:
            for buy in buys:
                self.write(
                    "POST",
                    "/api/order/po-line/",
                    "%s in %s" % (buy.offer.sku, order["reference"]),
                    {
                        "order": order["pk"],
                        "part": buy.offer.id,
                        "quantity": buy.quantity,
                        "purchase_price": i.plain(buy.unit),
                        "purchase_price_currency": buy.offer.currency or "",
                        "auto_pricing": False,
                        "merge_items": False,
                    },
                )
        except i.Unanswered:
            raise
        except i.SiteError:
            # Half an order is of no use to anybody, and was made a moment ago by this.
            self.write("DELETE", path, "withdrawing %s" % order["reference"])
            raise
        made = self.read(path, "purchase order %s" % order["reference"])
        return i.Placed(
            order["reference"],
            order["pk"],
            "%s/web/purchasing/purchase-order/%s" % (self.base, order["pk"]),
            made.get("total_price"),
            made.get("order_currency"),
        )

    def place(self, placed):
        self.write("POST", "/api/order/po/%s/issue/" % placed.id, "placing %s" % placed.reference, {})

    def ordered(self, marker):
        if self.role == i.PURCHASING:
            rows = self.all("/api/order/po/", "the purchase orders", search=marker)
            return [row["reference"] for row in rows if marker in str(row.get("description") or "")]
        return ["stock removal %s" % marker] if self.tracked(marker) else []

    # -- logging in --

    def asks(self):
        return {
            "url": ("The address of your InvenTree, such as https://inventree.example.com", False),
            "token": ("An API token of your InvenTree account", True),
        }

    def token_page(self, base):
        return base + "/web/settings/user"

    def account(self):
        return "%s at %s" % (self.read("/api/user/me/", "who you are").get("username"), self.base)


# Last, so that everything above is defined when PartCAD runs this.
if __name__ in ("login", "avail", "quote", "caps", "order", "open"):
    output = i.serve(InvenTree)
