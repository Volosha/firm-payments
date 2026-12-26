# One key has one final answer, also for a denial

We store the first 201 or 422 for a key and return the same answer for each retry. A denial for low funds therefore stays a denial after the payer gets money. Without this rule, a late network copy of a denied request can move money after the firm already saw "denied" and paid in another way.

## Considered Options

- **Check a denied request again:** a denial stores nothing and the code is simpler, but a late copy can pay.
- **Store only denials for low funds:** a late copy can pay if an unknown payee registers later.

## Consequences

- After a top-up, the client must send a new key.
- We do not store 400, 503 or an unknown payer. The client can use the same key again. An unknown payer has no firm row to link to.
- The same key with a different request returns 422 `idempotency_key_reused`. The key keeps its first answer. If we returned the old 201, the client would believe that the new payment is complete.
- A replayed answer has the original status and body, plus the header `Idempotent-Replayed: true`.
