# GUI and interactive workflows: component instructions

Applies to interfaces and interactive workflows in this directory. Also follow the root `AGENTS.md`.

- Follow existing UI patterns and state-management architecture; avoid duplicating functionality and logic in views.
- Test the user journey, not just component construction: initial state, loading, success, failure, empty or invalid-input, and recovery states as relevant.
- Keep labels, units, numerical formatting, validation messages and scientific terminology clear and consistent.
- Check keyboard access, focus order, accessible names and meaningful feedback for long-running tasks.
- Ensure UI actions do not silently discard user inputs, analysis settings or unsaved work.
- Exercise important interactions using the project's available GUI test tools; inspect screenshots where practical.
- Update user documentation for changed workflows and add release notes for user-visible changes according to the root policy.

**Evidence to report:** interactions exercised, states checked, accessibility checks and test references if available.
