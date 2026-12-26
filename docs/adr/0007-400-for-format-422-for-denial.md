# 400 for bad format, 422 for a business denial

The challenge defines 422 for a denied request, and FastAPI also returns 422 for validation errors by default. We change validation errors to 400, so a client can tell "fix the request" from "the payment is denied" by status. Each error also has a stable code.

## Considered Options

- **422 for everything:** it matches the FastAPI default, but the client must read the error code to tell the two cases apart.

## Consequences

- The status also shows what happens to the key: a 400 never uses it, and a 422 usually does (see [ADR 0002](0002-one-key-has-one-final-answer.md)).
