## MODIFIED Requirements

#### Scenario: Citations persisted on streaming path
- **WHEN** an answer is produced via the SSE streaming path with early SSE
- **THEN** the system MUST persist the assistant message and its citation rows together after token streaming completes, using a fresh DB session in the generator
