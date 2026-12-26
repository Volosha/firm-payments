# The idempotency key is optional

This replaces the "mandatory" part of [ADR 0001](0001-mandatory-idempotency-key-per-payer.md). Reviewers send the sample request from the challenge as written, and it must work. A request without the `Idempotency-Key` header is accepted and has no retry protection. The other rules for keys do not change.

## Considered Options

- **Mandatory header:** no client can forget it, but the sample from the challenge returns 400.

## Consequences

- A repeated request without a key pays again. The README must say this.
- A request without a key also stores a bulk payment row, with `NULL` as the key. `NULL` values are never equal in a unique constraint, so these rows never conflict.
- A header with an empty or badly formatted key still returns 400.
