# A parallel copy of a request waits and does not get 409

Two copies with the same key can arrive at the same time on two instances. The second copy waits on the unique constraint until the first transaction ends, and then returns the stored answer. If the first transaction rolled back, the second copy does the work.

## Considered Options

- **Return 409 at once:** the client learns immediately that the request is in progress. But we must first commit an "in progress" row, and clean it up after an instance crash.

## Consequences

- A client that expects 409 for a request in progress never gets it.
- A long wait ends with 503. The client then retries with the same key.
- The client timeout must be longer than the lock timeout.
