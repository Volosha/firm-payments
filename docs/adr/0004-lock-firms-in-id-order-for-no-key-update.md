# Lock all firms in id order with FOR NO KEY UPDATE

The service runs as several instances, and firms pay each other in both directions. One PostgreSQL transaction locks the payer and all payees in `id` order, then checks the funds and moves the money. The locks prevent an overdraft, and the fixed order prevents deadlocks between bulk payments.

Do not change the lock to plain `FOR UPDATE`. The insert of the bulk payment row takes a foreign key lock on the payer, and `FOR UPDATE` conflicts with that lock. In a test on PostgreSQL 16, `FOR UPDATE` caused a deadlock for two requests from one payer, and for A→B with B→A. `FOR NO KEY UPDATE` completed all of them.

## Considered Options

- **Conditional update (`WHERE balance_cents >= total`):** it prevents an overdraft, but the credits still lock other rows, so deadlocks stay possible.
- **`SERIALIZABLE` with retries:** each write path needs a retry loop, and a busy firm causes many retries.

## Consequences

- Requests that share a firm run one after another. The transaction must stay short and must not call other services.
- A lock timeout or a deadlock returns 503.
- Other services that change balances must use a relative update. If they lock several firms, they must use `id` order.
- A check constraint blocks a negative balance if the code has a bug.
