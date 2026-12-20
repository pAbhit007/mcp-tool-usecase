# Specification changes

| ID | Date | Section | Change | Reason |
|---|---|---|---|---|
| C-00 | 2026-12-20 | all | v1.0 baseline written before implementation | — |
| C-01 | 2026-12-20 | §4, AC-14 | Arguments that break the input schema return the SDK's own `isError` message, not our `{"error": {"code": "VALIDATION_ERROR"}}` body. The service layer still returns `VALIDATION_ERROR`. | In `mcp` 2.4.0, MCPServer validates arguments against the generated schema before the tool function is called, and formats the failure itself. Replacing that would mean dropping typed schemas, which clients use to discover the tools. |
| C-02 | 2026-12-20 | §4, AC-14 | Unknown argument names are ignored instead of rejected (`additionalProperties: false` dropped). | The SDK's generated argument model ignores extra fields, and changing that needs a custom model per tool. Security is unaffected: no tool takes identity, role or nonprofit as an argument (SEC-02), and a test checks that a note trying to grant a role has no effect. |
