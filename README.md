# InvenTree for PartCAD

[InvenTree](https://inventree.org) as two suppliers of what your [PartCAD](https://partcad.org) designs are made of,
made for `//pub/svc/inventory/inventree` in the public index:

* **`:stock`** is what is on your shelves already. What is reserved for something else is not
  there. When there are too few for what you need, those are taken and only the rest is bought.
  It is free of charge, or, with `useCost`, at the cost InvenTree has for it;
* **`:purchasing`** is the vendors InvenTree knows, at the prices it has for them. An order is a
  purchase order in InvenTree, left for you to review and send.

Both are one script, `inventree.py`, over [InvenTree's API](https://docs.inventree.org/en/stable/api/). They need PartCAD 0.10.149 or
newer.

## Setting it up

Import this package into yours and list both among its suppliers. What is on the shelf is free,
so it is taken from there before anything is bought:

```yaml
dependencies:
  inventree:
    type: git
    url: https://github.com/partcad/svc-inventory-inventree

suppliers:
  "inventree:stock":
  "inventree:purchasing":
```

Make an API token in InvenTree's web interface, in your account's settings under
**Security > Access Tokens**. Then:

```shell
pc login inventree:stock
```

which asks for InvenTree's address and the token, checks them, and saves them for both
providers. `INVENTREE_API_HOST` and `INVENTREE_API_TOKEN`, which InvenTree's own Python client
reads, do as well.

## Using it

```shell
pc supply find :my-robot#1
pc supply quote :my-robot#1
pc supply order --provider inventree:stock <the cart id it printed>
```

A part is looked up by the `vendor` and `sku` it declares:

| the part's `vendor` | its `sku` is |
| --- | --- |
| a supplier in InvenTree | the supplier part's SKU |
| a manufacturer in InvenTree | the manufacturer part's MPN |
| `inventree` | the part's IPN, or its name |

| `pc supply order` of | does in InvenTree |
| --- | --- |
| `:stock` | **removes the stock** at once, with a `PartCAD-...` marker in the stock history |
| `:purchasing` | makes a **pending purchase order** per supplier, or an issued one with `placeOrders` |

`pc supply order` says what it is about to do and what it comes to, and asks first. A quote is
ordered once: what it made is looked for by its marker, and a second order of the same quote is
refused.

```shell
pc supply open -p inventree:stock :my-robot
```

opens the part's page in InvenTree, in the browser `pc login` uses. **Find in...** on a part in
PartCAD's editor extension does the same. Without a part, or with one InvenTree does not have, its
Stock page opens, or its Purchasing page for `:purchasing`. This needs a PartCAD that has
`pc supply open`.

## Settings

Enrich a provider in your package, and list that one among its suppliers:

```yaml
providers:
  shelves:
    type: enrich
    source: "inventree:stock"
    with:
      useCost: true
      location: Garage
```

or set them for yourself in `~/.partcad/config.yaml`, under `parameters:` and the full name of
the provider, the one `pc login` said.

| | | |
| --- | --- | --- |
| `:stock` | `useCost` | Count what is taken at the cost InvenTree has for it, and not as free (0.00). What has no cost there has no price then |
| `:stock` | `location` | Take from this place alone, and what is inside it |
| `:stock` | `currency` | What to say 0.00 in. Yours unless said |
| `:purchasing` | `placeOrders` | Place the purchase orders, rather than leaving them as drafts |

## Good to know

* Stock counts when InvenTree has it as in stock, "OK", not expired, not serialized and not
  allocated. What expires first is taken first, and then what came first.
* `useCost` counts the purchase price of the stock items that would be taken.
* A supplier part is priced by its price breaks and its pack quantity. InvenTree also keeps a
  base cost and an order multiple on a supplier part and does not say them over its API, so
  neither is in a quote.
* InvenTree removes what there is when somebody else was quicker, and calls it done. The
  order fails then, and says how many were taken.
* When there are fewer than you need, `pc supply` takes those from here and asks your next
  supplier for the rest: with four of ten screws free, six are bought. That takes PartCAD
  0.10.155 or newer; an older one takes all of a part from one supplier.
* An order is of all that was quoted: when some of it is no longer there, nothing is taken.
* A quote is before tax and shipping, and in one currency.

## What it was checked against

Run by hand against InvenTree 1.7.8, for everything in this README but `pc supply open`, whose
addresses were only held to the routes of InvenTree's demo server. Releases before 1.7 keep the
stock history elsewhere: that is looked in as well, which the tests cover and no live server has.

## Tests

```shell
pip install partcad pytest
pytest
```
