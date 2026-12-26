# Store bulk payments and payments, not a double-entry ledger

We add a bulk payment table to the two given tables, and each payment links to its bulk payment and has a timestamp. We do not build a double-entry ledger. Client invoice payments also change balances outside this service, so a ledger here cannot explain the full balance.

## Considered Options

- **Double-entry ledger:** it is the standard for financial systems and can find a wrong balance. But it is complete only if every service writes to it. It also needs an opening entry for each firm, and it repeats the facts in `payments`.

## Consequences

- We can explain each transfer that this service makes, but not the full balance of a firm.
- Each payment has the payer, the payee and the amount, so we can build ledger entries from it later. We cannot rebuild the balance after each payment.
