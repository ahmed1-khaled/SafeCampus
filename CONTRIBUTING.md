# Contributing

Keep changes small and testable. Before opening a pull request:

1. Explain the behavior change and any setup change.
2. Add or update tests for the affected component.
3. Run the relevant tests from [docs/TESTING.md](docs/TESTING.md).
4. Keep keys, local databases, camera footage, datasets and training outputs out of commits unless a specific file is intentionally approved for publication.
5. Update the relevant README or component documentation when the run command, API contract or policy behavior changes.

Avoid adding broad exception handling that hides failures. Keep detection, verification, policy decisions and human review as separate steps.
