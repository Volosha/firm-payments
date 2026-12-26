# The service does not authenticate the caller

The payer firm comes from the request body, so any caller that can reach the service can debit any firm. The challenge does not mention authentication, so we document this risk and do not build a solution. A gateway in front of the service must authenticate the caller and check its right to act for the payer firm.

## Considered Options

- **API key per firm in this service:** it closes the hole, but it adds a table and setup steps that the challenge does not ask for.

## Consequences

- The service must not be open to the internet without the gateway.
- Error messages must not show a firm balance.
