# Firm Payments: bulk payment service

One firm pays many firms in one request. The service completes all payments or none.

- `POST /bulk-payments` with the JSON body from the challenge.
- **201:** the payments are stored, the payer is debited, and each payee is credited.
- **422:** the request is denied and no money moves.

Stack: Python, FastAPI, SQLAlchemy (async), asyncpg, PostgreSQL 16, Alembic.

## Run

You need Docker.

```bash
docker compose up --build -d
docker compose run --rm api python -m app.seed
```

The second command loads the three sample firms from the challenge. Send the sample request:

```bash
curl -i http://localhost:8000/bulk-payments \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: august-2026' \
  -d '{
    "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
    "payments": [
      {"amount": "6250", "payee_firm_uuid": "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25", "description": "Overflow returns, August 2026"},
      {"amount": "5800.5", "payee_firm_uuid": "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25", "description": "Amended returns, August 2026"},
      {"amount": "1200.75", "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10", "description": "Bookkeeping cleanup, 3 clients"}
    ]
  }'
```

Send it again: the answer is the same, with the header `Idempotent-Replayed: true`, and the balances do not change.

**The `Idempotency-Key` header is optional for one reason only: the sample request from the challenge has no such header, and it must work as written.** A payment API for real clients should require it. Without the key, the service cannot recognize a retry, so each copy of a request pays again.

Check the balances ($36,748.75, $1,700.75 and $14,050.50 after one payment):

```bash
docker compose exec db psql -U postgres firm_payments -c 'SELECT name, balance_cents FROM firms ORDER BY id'
```

The API documentation is at <http://localhost:8000/docs>.

## Verification

- **73 tests** pass on a local PostgreSQL 16. Before I removed 13 redundant cases, the full suite also passed in Docker. The tests send parallel requests to two service processes and check the stored money.
- **The tests can fail.** I removed the row lock, changed the lock order, used `FOR UPDATE`, and removed the check for a reused key. The tests failed each time.
- **The steps in "Run"** work in Docker. The balances match the challenge, and a retry with the same key does not pay again.
- **Two AI reviews**, one against the spec and one against my coding rules. The spec review found that one stuck lock could use all database connections. This is fixed and has a test.

### Run the tests

```bash
docker compose run --rm --build test
```

To run the tests without Docker, you need [uv](https://docs.astral.sh/uv/) and a PostgreSQL user that can create databases:

```bash
DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@localhost:5432/postgres uv run pytest
```

The tests create their own database and drop it at the end. They start two service processes on that database, send HTTP requests to both in turn, and check the stored money. There are no mocks. After every test they check that no balance is negative, that the sum of all money did not change, and that the payment rows match their batch.

## Solution

One database transaction does all the work ([`app/transfer.py`](app/transfer.py)):

1. Insert a `bulk_payments` row. This claims the idempotency key. A parallel copy waits here.
2. Lock the payer and all payees in one statement, in `id` order.
3. Check for a self-payment, an unknown payee and low funds.
4. Debit the payer, credit the payees, insert the payments, and commit.

The locks are in PostgreSQL and not in the process, so any number of instances is safe. The lock order prevents deadlocks when firms pay each other at the same time. A crash before the commit changes nothing.

### Answers

| Status | Code | Final for the key |
|---|---|---|
| 201 | | Yes |
| 400 | `invalid_request` | No |
| 422 | `self_payment`, `unknown_payee`, `insufficient_funds` | Yes |
| 422 | `unknown_payer` | No, there is no firm to link the key to |
| 422 | `idempotency_key_reused`: the key belongs to a different request | No, the key keeps its first answer |
| 503 | `temporarily_unavailable`: a lock timeout, a deadlock, or no free database connection for 5 seconds | No, send the same request again |

### Idempotency key

- **The header is optional only for the sample request from the challenge** ([ADR 0008](docs/adr/0008-optional-idempotency-key.md)). My first design made it mandatory ([ADR 0001](docs/adr/0001-mandatory-idempotency-key-per-payer.md)), and a real client must always send it.
- **A denial is final for its key.** After a top-up, send a new key. Otherwise a late network copy of a denied request could move money after the firm saw "denied".
- **There is no 409.** A parallel copy waits for the first request and gets its answer. A long wait returns 503. The limit is 5 seconds for a free database connection, and then 5 seconds for each lock. A request that waits for several locks takes longer, so use a client timeout well above 10 seconds. A retry must use the same key.
- **After a 500 or a lost connection, the result can be unknown.** With a key, a retry is always safe. Without a key, a retry can pay twice.

### Differences from the challenge

- **400 and 422:** bad format returns 400, so the client can tell a badly formatted request from a denied one.
- **`BIGINT` for cents:** `INTEGER` stops at $21,474,836.47.
- **New table `bulk_payments`**, and new columns `bulk_payment_id` and `created_at` in `payments`. They store the key and its answer, link each payment to its request, and keep a record of denials.
- **Check constraint on the balance:** the database rejects a negative balance, also after a future code bug.

The reasons and the other options are in [`docs/adr`](docs/adr). The full design is in [`docs/spec.md`](docs/spec.md).

## Issues

- **`FOR UPDATE` causes deadlocks here.** The foreign key of the `bulk_payments` row already holds a weak lock on the payer, and `FOR UPDATE` conflicts with it. `FOR NO KEY UPDATE` does not, and it still blocks a second balance change ([ADR 0004](docs/adr/0004-lock-firms-in-id-order-for-no-key-update.md)). The concurrency tests fail with `FOR UPDATE`.
- **FastAPI returns 422 for bad format.** The service changes this to 400.
- **Some valid JSON text cannot be stored.** PostgreSQL rejects a NUL character and half of a surrogate pair. Both return 400 and not 500.

## Assumptions and risks

- **No authentication.** Any caller that can reach the service can debit any firm. A gateway must authenticate the caller and check its right to act for the payer.
- **A payment to yourself and an unknown payee deny the entire request.**
- **No limit on the number of payments.** A very large batch holds locks on many firms, and other requests for these firms wait.
- **Other services also change balances.** They must use a relative update (`balance_cents = balance_cents + x`), and lock several firms in `id` order.
- **One stuck lock can block an instance for a short time.** Requests that wait for the lock can use all database connections of the instance (15). Requests for other firms can then get a 503 too, until the lock waits end.

## Possible improvements

- **A double-entry ledger.** It could explain the full balance of a firm, but only if every service that changes balances writes to it. Client invoice payments change balances outside this service, so a ledger here would be incomplete.
- Authentication, a limit on payments per request, and endpoints to read batches.
- Make the idempotency key mandatory for real clients.

## How I worked

I used one AI tool, **Claude Code**. The two main sessions are:

1. **Design:** it asked me questions about each decision, then wrote the spec and the ADRs from my answers. Log: [`ai-logs/01-design-and-spec.md`](ai-logs/01-design-and-spec.md).
2. **Implementation:** it wrote the code and the tests from the spec, then reviewed the result. I changed the key to optional during this session. Log: [`ai-logs/02-implementation.md`](ai-logs/02-implementation.md).

The logs are not edited, with one exception: my work email and the names of private files and folders are replaced with `[hidden: private data]`. The system context of Claude Code, hidden reasoning and image data are not included. Log 1 ends with my later request to remove redundant tests: only the request is there, not the rest of that turn.

I used custom skills: my modified copies of the [skills by Matt Pocock](https://github.com/mattpocock/skills). A skill is a file with instructions that Claude Code follows for one type of task.

| Skill | Session | What it does |
|---|---|---|
| `grilling` | 1 | Asks questions about a plan in rounds, with a recommended answer for each, until no decision is open |
| `to-spec` | 1 | Turns the conversation into a spec, without new questions |
| `domain-modeling` | 1 | Records the important decisions as ADRs |
| `deslop` | 1 | Finds and removes tests that only repeat other tests |
| `implement` | 2 | Builds the work from a spec and calls the next two skills |
| `tdd` | 2 | Writes a failing test first, then the code that makes it pass |
| `code-review` | 2 | Starts two separate reviewers: one for the spec and one for the coding rules |

## Two quick questions

- **How much time did you spend on this task?** Less than 3h
- **How proud are you of your work?** Fairly proud
