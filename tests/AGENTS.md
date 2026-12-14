# Tests and reference fixtures: component instructions

Applies to tests, fixtures and reference outputs in this directory. Also follow the root `AGENTS.md`.

- Test observable contracts and scientific invariants rather than incidental implementation details.
- Keep fixtures small, deterministic and isolated; control randomness and avoid network dependence where practical.
- Use independent analytical, benchmark or validated reference results for scientific assertions when possible.
- Document units, reference provenance and justified absolute/relative tolerances for numerical expectations.
- Do not loosen tolerances, skip failures or regenerate baselines solely to make tests pass; explain scientifically valid expectation changes.
- Cover failure paths, edge cases and regression reproductions, and ensure diagnostics identify the failed condition.
- Prefer targeted tests during iteration; expand scope when shared behaviour or risk warrants it.

**Evidence to report:** exact test commands, results, reference changes and any untested cases.
