# Mandatory idempotency key, unique per payer firm

Status: the key is now optional, see [ADR 0008](0008-optional-idempotency-key.md). The other decisions here are still valid.

The challenge request has no unique ID, so the server cannot tell a retry from a second real payment. Each request must have an `Idempotency-Key` header, and a request without it returns 400. The key is unique per payer firm, and we keep it forever.

## Considered Options

- **Optional header:** the PDF sample works without a change, but a client that forgets the key has no protection against a double payment.
- **Hash of the body as the key:** the client changes nothing, but two equal bulk payments can both be real.
- **Key unique for all firms:** one firm can block another firm by accident, for example with the key `august-2026`.
- **Keys that expire:** a late retry after the expiry pays again.

## Consequences

- The PDF sample returned 400 as written. This is why ADR 0008 makes the key optional.
- The key is a column in the bulk payment row. We keep that row as payment history, so there is no cleanup job.
