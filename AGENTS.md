# AGENTS.md

Instructions for autonomous development in this scientific software repository. Apply the relevant safeguards proportionately to the scope and risk of each task. Do not claim success without evidence.

## Understand and plan

Before editing, inspect the relevant code, tests, repository structure and documentation. Identify entry points, interfaces, dependencies, architectural boundaries and existing supported patterns. Do not copy deprecated, transitional or questionable patterns merely because they already exist.

Choose the workflow appropriate to the task:

- **Bug:** reproduce (where feasible) -> diagnose root cause -> fix -> regression test -> verify.
- **Feature:** define observable acceptance criteria -> design -> implement -> test -> verify.
- **Refactor:** establish baseline -> change without intended behavioural differences -> regression test.
- **Performance:** measure baseline -> identify bottleneck -> optimise -> measure again.
- **Architecture:** analyse alternatives and compatibility -> obtain review where needed -> implement -> verify.

Establish a verification strategy before implementation. Prefer the smallest correct change that fits established abstractions; do not introduce an alternative architecture or workaround merely for speed. If a bug cannot be reproduced, record the uncertainty and use the best available diagnostic evidence. Do not repeat speculative edits without new evidence.

## Legacy Code Rehabilitation

When assessing or rehabilitating an existing codebase,
follow REHABILITATION.md.

Begin with a strictly read-only repository audit.
Establish independent specifications and verification
before modifying production code.

Do not proceed from auditing to implementation
without explicit authorisation.

## 1. Scope and authority

- Work independently on routine, reversible changes within the requested scope. Inspect code, run permitted local commands and tests, and iterate on failures.
- Do not deploy, merge, publish, modify production systems, delete unrelated work, or perform destructive operations without explicit authorisation.
- Preserve unrelated working-tree changes. Do not revert them or include them in commits.
- Seek human input for materially ambiguous requirements, significant architectural or incompatible public API changes, security-sensitive decisions, or unresolved critical risks. Scientific changes requiring review are specified below.
- Keep changes focused; avoid unrelated refactors and dependencies unless necessary and justified.

## 2. Git Branching and Commit Policy

All new features and bug fixes must be developed on dedicated
Git branches with clearly scoped commits. A commit should contain one coherent, reviewable development step.

### 2.1 Branch Creation

Before modifying code:

1. Check the current Git branch and working-tree status.
2. Identify the appropriate base branch.
3. Create a new branch for new requested feature or bug fix.
4. Never implement new features or bug fixes directly on the main, or master branches.
5. Do not reuse an existing feature branch for unrelated work.
6. Preserve all unrelated uncommitted changes.

Use descriptive branch names:

- feature/<short-description>
- fix/<short-description>
- refactor/<short-description>

Examples:

- feature/add-batch-fitting
- fix/incorrect-error-propagation
- refactor/simplify-model-validation

If a suitable branch already exists for the same task,
continue using it rather than creating another branch.

If unrelated uncommitted changes prevent safe branch creation,
do not discard or overwrite them. Report the conflict and
request guidance when necessary.

### 2.2 Commit Organisation

Every feature or bug fix must have its own commits.

Requirements:

1. Never combine unrelated features or bug fixes in one commit.
2. Prefer logically coherent, independently reviewable
   commits.
3. Separate unrelated refactoring from functional changes.
4. Include relevant tests with the corresponding implementation
   change in a clearly related commit.
5. Do not commit generated files, temporary files, or unrelated
   modifications unless explicitly required.
6. Review staged changes before committing.
7. Ensure each commit has a descriptive message.
8. Do not amend or rewrite existing shared commits without
   explicit authorisation.

Use conventional commit messages:

- feat: add batch fitting support
- fix: correct uncertainty propagation
- refactor: simplify parameter validation
- test: add regression tests for fitting
- docs: document new fitting workflow

A feature may require multiple commits, but every commit
must belong to the same clearly defined development task.

### 2.3 Commit Verification

Before creating a commit:

1. Review git status.
2. Review the relevant git diff.
3. Run applicable targeted tests.
4. Run relevant formatting and static checks.
5. Stage only files belonging to the current task.
6. Review the staged diff.
7. Create the commit.

Do not create a commit containing known failing changes
unless explicitly authorised or the commit is intentionally
part of a documented work-in-progress workflow.

### 2.4 Branch Isolation

Each branch must represent one independently reviewable
feature, bug fix, or refactoring task.

Do not:

- Combine unrelated tasks in the same branch.
- Modify unrelated functionality.
- Merge unrelated branches automatically.
- Rewrite another contributor's history.

If a task reveals another independent problem, document
it separately rather than expanding the current branch
without justification.

### 2.5 Completion Requirements

A development task is complete only when:

- [ ] Changes are isolated on the appropriate task branch.
- [ ] Commits are logically organised.
- [ ] Commit messages describe the changes.
- [ ] Relevant tests and checks have passed.
- [ ] Documentation and release notes are updated.
- [ ] The final working-tree status has been reviewed.
- [ ] Remaining uncommitted changes are explained.

The final report must include:

- Branch name.
- Commit hashes and summaries.
- Files changed.
- Tests and verification results.
- Documentation and release-note status.
- Remaining uncommitted changes.
- Any unresolved issues.


## 3. Architecture and preventive safeguards

Treat the repository both as a product and as an example for future contributors and agents. Aim to eliminate recurring error classes, not merely individual symptoms.

- Prefer supported interfaces, clear ownership and low coupling. Preserve public contracts and backwards compatibility where required.
- Avoid circular dependencies, unnecessary global state, duplicated functionality, hidden dependencies and architectural exceptions.
- Before adding an abstraction or dependency, check whether an existing one can be improved or reused.
- Encode recurring constraints at the strongest practical level: **architecture/API design -> types and static checks -> automated tests and runtime assertions -> written guidance -> human review**. The order is a design preference, not a substitute for complementary safeguards.
- Where practical, make rules executable through linting, import restrictions, dependency checks, or interface validation. Verify that a new safeguard detects the original violation.
- When correcting a recurring defect, investigate its cause and similar occurrences; remove obsolete workarounds and update relevant examples within scope. Do not add another warning to this file if a reliable technical safeguard can prevent recurrence.
- Use comments to explain non-obvious invariants, scientific assumptions, public contracts and design decisions, not to excuse avoidable workarounds or restate code.

## 4. Implementation and verification

- Follow project naming, formatting, error-handling and testing conventions. Keep implementations understandable and avoid speculative complexity.
- Add or update tests for changed behaviour and relevant regressions. If changing an expected test result or reference value, explain why the new expectation is correct; never change expectations solely to obtain a pass.
- Start with targeted tests, formatting, linting and static checks for touched components; expand to integration, system and broader regression tests according to impact and risk. Agents may run both unit and system tests.
- Where applicable, run the affected component and verify observable behaviour, logs, errors and recovery paths. For GUI changes, exercise interactions and important states and inspect screenshots or recordings where available.
- A successful build or passing unit tests alone does not prove runtime or scientific correctness. Never report a check as passed unless it was executed and passed.
- Prefer deterministic, reusable verification tools and fixtures over repeated manual checks when the benefit justifies their maintenance. Consider property-based, state-machine, invariant or formal checks for complex behaviour, proportionate to risk.
- If a command fails, record the command, relevant error, likely cause and next action. If verification is blocked, report what remains unverified and the associated risk.


## 5. Scientific correctness

Scientific validity is separate from software correctness. For changes affecting calculations, models, fitting, data reduction or interpretation:

1. Identify the physical or mathematical model, assumptions, approximations, conventions, valid parameter ranges, units and dimensions.
2. Establish a baseline and independent acceptance evidence where practical: analytical solutions, published benchmarks, validated implementations, experimental reference datasets, invariants, limiting cases or convergence studies.
3. Check numerical conditioning, precision, convergence, parameter sensitivity and platform differences. Use justified absolute/relative tolerances, not arbitrary thresholds or exact floating-point equality without justification.
4. Test representative, boundary and pathological cases, and investigate unexpected numerical differences. Agreement with an earlier implementation is not sufficient independent validation.
5. Preserve and appropriately propagate measurement, statistical, numerical, model and parameter-estimation uncertainty. Do not silently change scientific assumptions or discard uncertainty information.
6. Document scientifically significant assumptions and validation evidence. Changes to physical models, reference truth, experimental interpretation, or unexplained discrepancies require human scientific review before acceptance.

## 6. Reproducibility and provenance

For scientific changes, make results traceable and reproducible to the extent practical:

- Preserve identifiable inputs, processing and calibration parameters, model and algorithm versions, output units, relevant metadata and links to original experimental data. Never silently overwrite raw data.
- Use existing environment/dependency management. Record relevant Python, library, compiler, OS, architecture, build, acceleration and random-generator settings when they affect results.
- Use version-controlled, deterministic test fixtures where practical; document tolerances and reference-data provenance. Avoid uncontrolled network dependencies and follow repository policy for large datasets.
- Define acceptable numerical reproducibility and disclose limitations.

## 7. Documentation and release notes

- User documentation: `docs/`. Developer documentation: `dev-docs/`.
- For algorithm or property changes, update relevant code-level summaries/property descriptions and documentation. For GUI or workflow changes, update user guidance when behaviour changes need explanation.
- Release notes: `docs/source/release/`. Follow `ReleaseNotesGuide.md` and use the appropriate `New_features` or `Bugfixes` subdirectory.
- Every user-facing change needs a release note unless the guide explicitly exempts it. Write for scientific users, not developers. Pure internal refactors, tests and developer-documentation changes generally do not require notes, subject to the guide.

## 8. Component-specific instructions

Apply this root file to the entire repository. Additional `AGENTS.md` files may be placed in component directories; they apply to work within their directory subtree and should add only component-specific rules. Read applicable instructions from the repository root down to the affected files. If instructions conflict, follow the more specific instructions unless they would weaken safety, scientific validity, or an explicit project-wide requirement; flag unresolved conflicts.

Suggested components (adapt directory names to the actual repository; do not create directories solely to match these examples):

- `scientific/AGENTS.md`: physical models, units, numerical accuracy and independent benchmarks.
- `reduction/AGENTS.md`: raw data integrity, calibration, metadata, uncertainty and reproducible reduction.
- `gui/AGENTS.md`: interaction states, accessibility, responsiveness and GUI testing.
- `tests/AGENTS.md`: deterministic fixtures, regression tests and defensible expected results.
- `docs/AGENTS.md`: scientific-user documentation, examples and release-note coordination.

Do not duplicate the general workflow, permissions, reporting or completion checklist in child files. Prefer short, testable component rules with references to existing commands and documentation. The accompanying templates are illustrative until mapped to real project paths and tooling.

## 9. Autonomous and multi-agent work

Use one agent for straightforward tasks. Delegate only genuinely independent work when parallelism improves results; assign clear scope, outputs and verification criteria, avoid overlapping edits, and review integrated results. For complex scientific changes, separate scientific analysis, implementation and independent numerical validation where useful. The coordinating agent remains accountable.

Do not scale an unreliable workflow. Before increasing autonomy, establish boundaries, executable safeguards, reproducible checks, failure detection, recovery and review/revert mechanisms. Avoid repeated exploration, unnecessary agents, expensive unchanged test reruns and unproductive loops. Escalate when further attempts yield no new evidence.

## 10. Completion and reporting

Before reporting, inspect `git status` and the relevant `git diff`. A task may be reported as **complete** only when applicable criteria are met:

- [ ] Requested behaviour and acceptance criteria are addressed.
- [ ] Architecture, interfaces and unrelated work are preserved as required.
- [ ] Relevant tests and static checks pass; runtime behaviour is verified where practical.
- [ ] Relevant regression coverage and preventive safeguards are in place where justified.
- [ ] For scientific changes: physical validity, numerical accuracy, uncertainty and reproducibility have been assessed using appropriate evidence; required human review is obtained.
- [ ] Documentation and release-note requirements are satisfied.
- [ ] No known critical regression or unexplained scientific discrepancy remains.

If a criterion is unmet, report the task as partial or blocked rather than claiming completion.

Final reports must be concise and factual, covering:

1. **Summary and changed files:** what changed and why.
2. **Verification:** commands/checks run and results, including scientific evidence where applicable.
3. **Not run or blocked:** checks omitted, reasons and remaining risks.
4. **Documentation and release notes:** updated files or why not required.
5. **Follow-up:** only necessary outstanding decisions or actions.

**Guiding principle:** Make correct implementations easy, incorrect implementations detectable, and verification reproducible. Optimise for reliable engineering progress rather than code volume or agent activity.
