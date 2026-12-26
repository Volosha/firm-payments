# Spec: Firm Payments, bulk payment service

Status: ready for implementation. Source: the TaxDome technical challenge "Firm Payments" and the design ledger D1–D23. The mark (Dn) links a statement to its ledger decision. The mark (default) shows a choice that the ledger did not settle.

## Problem Statement

A firm on the platform owes money to many other firms. Paying them one by one is slow. The firm wants to send one request that pays everyone.

The firm also needs to trust the result:

- If the balance cannot cover every payment, no payment happens.
- If the network fails and the client sends the request again, the firm pays once.
- If two requests arrive at the same time on two server instances, they cannot spend the same money.

The challenge request has no unique ID. The server therefore cannot tell a retry from a second real payment without an extension to the contract.

## Solution

A web service with one endpoint receives a bulk payment request from one payer firm. The service either completes all payments or none.

- **Success:** the service stores the payments, debits the payer, credits each payee, and returns 201.
- **Business denial:** the service moves no money and returns 422 with a stable error code.
- **Retry:** the client can send an `Idempotency-Key` header. The same key with the same request always gives the same final answer, and the money moves at most once.

## User Stories

### Payer firm

1. As a payer firm, I want to pay many firms in one request, so that I do not pay them one by one.
2. As a payer firm, I want the entire request to be denied when my balance is too low, so that I never have a half-paid batch.
3. As a payer firm, I want to pay the same firm more than once in one request, so that each debt keeps its own amount and description.
4. As a payer firm, I want to spend my full balance to exactly zero, so that I can use all my money.
5. As a payer firm, I want my balance never to go below zero, so that I do not owe money to the platform.
6. As a payer firm, I want a retry with the same key to pay only once, so that a network error does not cost me money.
7. As a payer firm, I want two parallel copies with one key to pay only once, so that a double click is safe.
8. As a payer firm, I want two different parallel requests to respect my real balance, so that I cannot overspend.
9. As a payer firm, I want a denied request to stay denied for its key, so that a late network copy cannot move money after I top up.
10. As a payer firm, I want to send a new key after a top-up, so that I can try the same payments again.
11. As a payer firm, I want a payment to myself to be denied, so that a client bug does not create a meaningless record.
12. As a payer firm, I want a request with an unknown payee to be denied in full, so that I can correct it and send it again.
13. As a payer firm, I want my idempotency keys to be separate from the keys of other firms, so that another firm cannot block my payment.

### Payee firm

14. As a payee firm, I want my balance to increase by the exact amount, so that no cent is lost.
15. As a payee firm, I want to receive every payment in a batch that pays me several times, so that no credit is overwritten.
16. As a payee firm, I want to receive payments from several firms at the same time, so that parallel credits are all counted.
17. As a payee firm, I want to pay a firm while that firm pays me, so that neither request fails because of the other.
18. As a payee firm, I want a balance above $21,474,836.47, so that a type limit does not block my income.
19. As a payee firm, I want each payment to keep its description, so that I know what the payment is for.

### API client developer

20. As an API client developer, I want a request without a key to work, so that I can send the sample from the challenge as written.
21. As an API client developer, I want a retry to return 201 with the same body, so that my code needs no special case.
22. As an API client developer, I want a header that marks a replayed answer, so that I can see it in my logs.
23. As an API client developer, I want an error when I use an old key with a different request, so that my bug does not hide a lost payment.
24. As an API client developer, I want a different status for bad format and for a business denial, so that I know whether to fix my code or my data.
25. As an API client developer, I want a stable error code in each error body, so that I do not parse text.
26. As an API client developer, I want JSON spaces and field order to have no effect on a retry, so that a different serializer does not break it.
27. As an API client developer, I want to know that 503 is safe to retry with the same key, so that I can automate retries.
28. As an API client developer, I want to know that the service waits and does not return 409, so that I choose a correct client timeout.
29. As an API client developer, I want a batch ID in the response, so that I can use it in support questions.
30. As an API client developer, I want unclear amounts such as `1e3` to be rejected, so that the service never guesses an amount.

### Platform operator

31. As a platform operator, I want to run several instances behind a load balancer, so that correctness does not depend on one process.
32. As a platform operator, I want a long lock wait to end with an error, so that one stuck transaction does not use all database connections.
33. As a platform operator, I want each payment to link to its batch and to have a timestamp, so that I can explain a transfer.
34. As a platform operator, I want a record of denied requests, so that I can answer a client who asks why a payment failed.
35. As a platform operator, I want the database to reject a negative balance, so that a future code bug cannot create one.
36. As a platform operator, I want an instance crash in the middle of a request to change nothing, so that I do not repair balances by hand.

### Reviewer

37. As a reviewer, I want to clone, install and run the service with a few commands, so that I can check it quickly.
38. As a reviewer, I want the PDF sample to work as written and a ready command with the key header, so that I can check the service at the first try.
39. As a reviewer, I want tests that send parallel requests to a real database, so that I can trust the claims about safety.
40. As a reviewer, I want each difference from the challenge text explained, so that I can judge the decision.

## Implementation Decisions

### Stack

- Python, FastAPI, SQLAlchemy in async mode, PostgreSQL (D2, D3, D12). The driver is asyncpg (default).
- Alembic creates the tables (D23). It runs once as a separate Compose step, not at app start, so instances do not run it in parallel (default).
- A separate command loads the three sample firms. Sample data does not belong in a migration (default).

### Schema

- **`firms`** keeps all columns from the challenge.
  - `balance_cents` is `BIGINT` instead of `INTEGER` (D8).
  - A check constraint keeps the balance at zero or more (D10).
  - `uuid` is unique.
- **`payments`** keeps all columns from the challenge.
  - `amount_cents` is `BIGINT` (D8), and a check constraint keeps it above zero (default).
  - New columns: a reference to the bulk request, and `created_at` (D1).
- **`bulk_payments`** is a new table with one row per accepted request (D1, D11). It holds:
  - a UUID as the public batch ID (default)
  - the payer firm
  - the idempotency key, empty if the client sent no key
  - the request fingerprint
  - the status, `completed` or `denied`
  - the denial code, only for `denied`
  - the payment count
  - the total in cents, only for `completed`, because the total of a denied request can be larger than `BIGINT`
  - `created_at`
- The pair of payer firm and idempotency key is unique (D13). Keys never expire (D20).

### API contract

- The endpoint is `POST /bulk-payments` (default). The body is exactly the body from the challenge.
- The `Idempotency-Key` header is optional (this replaces D5, see ADR 0008). Without it, each copy of a request pays again. A key has 1 to 255 printable ASCII characters (default).
- The service does not authenticate the caller (D7).

| Status | When | Stored for the key |
|---|---|---|
| 201 | All payments are complete | Yes |
| 400 | Bad JSON, bad field, empty payment list, bad key | No |
| 422 `unknown_payer` | The payer does not exist | No, there is no firm to link to |
| 422 `self_payment` | The payer is also a payee | Yes |
| 422 `unknown_payee` | At least one payee does not exist | Yes |
| 422 `insufficient_funds` | The balance is lower than the total | Yes |
| 422 `idempotency_key_reused` | The key exists with a different request | No, the key keeps its first answer |
| 503 | A lock timeout, a deadlock, or no free database connection for 5 seconds | No, the client retries with the same key |

- A self-payment denies the entire request (D9). Every stored denial is final for its key (D15, D19).
- When several denials apply, the first one in the table order wins (default). The `idempotency_key_reused` check runs before all checks except `unknown_payer`.
- FastAPI returns 422 for validation errors by default. The service changes this to 400 (D6).
- The 201 body has the batch ID, status, payment count and total. The total is a dollar string, as in the request (D21).
- An error body has a stable code and a readable message. The `insufficient_funds` message does not show the balance, because the caller is not authenticated (default).
- A replayed answer has the original status and body, plus the header `Idempotent-Replayed: true` (D21). This also applies to a replayed denial.

### Validation

- `amount` is a JSON string with digits, and optionally a dot with one or two digits (D16).
  - Valid: `"300"`, `"5800.5"`, `"1200.75"`.
  - Invalid: `"0"`, `"0.00"`, `"1.234"`, `"1e3"`, `"+1"`, `"-5"`, `" 5 "`, `".5"`, `"5."`, `"NaN"`, non-ASCII digits, and JSON numbers.
  - At most 15 digits are valid before the dot (default).
- The service converts amounts to integer cents and never uses float.
- `description` is mandatory and can be empty. Text that PostgreSQL cannot store, such as a NUL character, returns 400 (default).
- UUIDs become lowercase before the lookup, because the `uuid` column is `TEXT` (default).
- The service ignores unknown JSON fields (default).

### Transfer algorithm

One database transaction at the `READ COMMITTED` level covers steps 2 to 7.

1. Validate the key and the body. Return 400 for an error.
2. Set `lock_timeout` for this transaction to 5 seconds. The value is one constant (default).
3. Find the payer without a lock. Return 422 `unknown_payer` if it does not exist.
4. Insert the bulk request row, and do nothing on a conflict.
   - A parallel copy waits here until the first transaction ends (D18).
   - On a conflict, read the stored row and compare the fingerprint. Return the stored answer or `idempotency_key_reused`.
5. Lock the payer and all payees in one statement, in `id` order, with `FOR NO KEY UPDATE` (D10).
6. Check for a self-payment, an unknown payee and low funds. For a denial, store the status and the code, commit, and return 422.
7. Debit the payer once. Credit each payee once with the sum of its payments. Insert one payment row per entry. Commit, and then return 201.

- Balance updates are relative: new balance = current balance + change. The code never writes a balance that it calculated before the lock.
- The transaction contains no network call except to the database.
- The fingerprint is a hash of the parsed request: payer, then each payment in order with cents, payee and description. `"300"` and `"300.00"` therefore match (D14).
- There is no payment limit (D17). Statements pass firm UUIDs as one array and insert payments in chunks, because PostgreSQL limits the number of parameters per statement.

### Why `FOR NO KEY UPDATE`

The bulk request row has a foreign key to the payer. The insert in step 4 takes a `FOR KEY SHARE` lock on that payer row. `FOR UPDATE` conflicts with this lock, so parallel requests can block each other even with `id` order. `FOR NO KEY UPDATE` does not conflict with it, and still blocks a second balance change.

A test on PostgreSQL 16 with two parallel sessions confirmed this:

| Case | `FOR UPDATE` | `FOR NO KEY UPDATE` |
|---|---|---|
| Two requests from the same payer | Deadlock | Both complete |
| A pays B while B pays A | Deadlock | Both complete |

The same test confirmed that a parallel insert of one key waits for the first transaction, and that `lock_timeout` stops this wait.

### Failure cases

| Failure | Result |
|---|---|
| Crash or cancelled task before commit | Full rollback. A retry does the work. |
| Lost response after commit | A retry gets the stored 201. |
| Error during commit, result unknown | The client retries with the same key. The result is correct in both cases. Without a key, a retry can pay twice. |

## Testing Decisions

- A good test sends HTTP requests and checks the response and the stored money. It does not check internal functions or SQL text. It fails when a money rule breaks, not when the code changes shape.
- There is one seam: the HTTP endpoint with a real PostgreSQL behind it (D22). The service has no read endpoint, so tests read balances and payments from the database.
- Mocks and SQLite are not allowed, because they cannot show row locks.
- Tests commit on separate connections. A shared connection with a rollback after each test hides lock bugs (default).
- The database address comes from the environment, so tests run with Compose or with a local PostgreSQL (default).
- There is no prior art, because this is a new repository.

### Invariants after every test

- No balance is negative.
- The sum of all balances does not change.
- Each key has at most one completed batch.
- The payment rows of a completed batch add up to its total.

### Cases

1. **PDF sample without a key:** 201, and the balances are $36,748.75, $1,700.75 and $14,050.50.
2. **Exact balance:** the payer reaches zero. One cent more gives 422, and nothing changes.
3. **Parallel overspend:** many requests with different keys together exceed the balance. Only the affordable number completes.
4. **Opposite payments:** many A→B and B→A requests run in parallel. All complete without a deadlock.
5. **Parallel copies:** 20 requests with one key run in parallel. One batch exists, and all answers are 201 with the same body.
6. **Retry after success:** same body, with the replay header.
7. **Retry after denial:** the payer gets money between the requests. The answer stays 422, and no money moves.
8. **Key reuse:** a changed amount gives 422 `idempotency_key_reused`. The same values with other JSON formatting give a replay.
9. **Same key for two payers:** both requests complete.
10. **Denials:** self-payment, unknown payee and unknown payer. The first two are final for the key.
11. **Bad input:** a table of invalid amounts, bodies and keys gives 400. The key is still usable after that.
12. **Failure in the middle:** a forced database error during the payment inserts changes nothing, and the key is still usable.
13. **Lock timeout:** another connection holds a firm lock. The answer is 503, and a later retry with the same key completes.
14. **Full connection pool:** a stuck lock blocks more requests than there are connections. All answers are 503 in limited time.
15. **Large batch:** the number of payments is above the database parameter limit, and the request completes.

## Out of Scope

There is no time limit, but the service contains only what makes the transfer correct (D4).

- Authentication and authorization of the caller.
- A double-entry ledger.
- Endpoints to read balances, batches or payments.
- Refunds, reversals and scheduled payments.
- Currencies other than US dollars.
- A limit on payments per request, and rate limits.
- Notifications to firms after a payment.
- The invoice service that adds client money to balances.

## Further Notes

### README content

The challenge asks for the solution, the issues, the assumptions, possible improvements, and how to run and verify the service. The README must also state:

- **Optional key (ADR 0008):** the PDF sample works without the key header, but each copy then pays again. The README gives a ready `curl` command for the sample with the header.
- **400 and 422 (D6):** why bad format is not 422.
- **No 409 (D18):** a parallel copy waits for the first request and gets its answer. A client that expects 409 for a request in progress does not get it. A long wait returns 503. The client timeout must be longer than the lock timeout, and a retry must use the same key.
- **Access risk (D7):** any caller can debit any firm. A gateway must authenticate the caller and check its right to act for the payer.
- **Lock-time risk (D17):** a very large batch holds locks on many firms.
- **`BIGINT` (D8)** and the **extra table and columns (D1)** as differences from the challenge schema.
- **Rule for other services:** change balances only with a relative update, and lock several firms in `id` order.
- **Next step (D11):** a double-entry ledger, and why it is not built. It explains the full balance only if every service that changes balances writes to it.
- The two questions at the end of the challenge: the time spent and how proud the author is.

### Delivery

- The repository needs a real commit history.
- The challenge asks for unedited AI conversation logs. Check the export for private data before you share it.
