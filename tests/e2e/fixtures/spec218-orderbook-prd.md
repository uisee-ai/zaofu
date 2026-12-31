# Orderbook

Deliver a small, installable order register for Python 3.12. Use the standard library. A customer can create an order, restart the program and look it up. Operations can query and export the same filtered orders for reconciliation.

From a clean source checkout, `python3 build.py --output /out/orderbook.pyz` produces a standalone zip application. Copying that single file to another directory must suffice. Run it as `python3 orderbook.pyz --store PATH COMMAND`. Each invocation is a separate process. Document the commands and ship tests.

- `add --id ID --date YYYY-MM-DD --cents INTEGER` persists one order. A duplicate ID or invalid date or amount must exit nonzero and leave existing records intact. Amounts are nonnegative integers.
- `get --id ID` prints one JSON object with exactly `id`, `date` and integer `cents`. Missing IDs exit nonzero.
- `list --from YYYY-MM-DD --through YYYY-MM-DD` prints a JSON array of the matching objects. Both dates are inclusive. Sort by date and then by ID.
- `export --from YYYY-MM-DD --through YYYY-MM-DD` prints CSV with header `id,date,cents` and the same ordered rows as `list`. Empty ranges return an empty JSON array or header-only CSV. A reversed range is invalid.

Keep persistence, query and export covered through clean final installation. Provide actionable error messages for rejected input.
