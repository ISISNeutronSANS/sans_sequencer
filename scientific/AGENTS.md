# Scientific algorithms: component instructions

Applies to numerical kernels, physical models,scientific algorithms and fitting, optimisers and inference in this directory. Also follow the root `AGENTS.md`.

- Identify the governing equations, parameter conventions, units, domains and assumptions before editing an algorithm.
- Preserve public model semantics, output shapes, unit conventions, bounds, constraints, and scientifically meaningful defaults unless the task explicitly changes them.
- Check dimensions, limiting cases, invariants, singularities, transformations, convergence and numerical stability.
- Compare changed results with an independent analytical or trusted numerical reference where available; do not use only old output as scientific truth.
- Distinguish measurement errors, numerical errors, parameter uncertainty and model inadequacy.
- Validate weighting, covariance handling, residual definitions, degrees of freedom and reported fit statistics where applicable.
- Justify numerical tolerances and investigate discrepancies rather than blindly updating snapshots.
- Assess precision, conditioning, vectorisation, performance and platform variation when relevant.
- Test synthetic cases with known parameters, noisy data, degenerate/poorly identifiable parameters and boundary solutions.
- Check convergence and failure reporting, initialisation sensitivity, reproducible random generators and numerical stability.
- Do not treat a converged optimiser as proof of a correct model or unique solution; surface diagnostics and limitations.
- Validate changed predictions against analytical limits or independent implementations where possible.
- Document changes to physical assumptions or interpretation and request scientific review for substantive model changes.


**Evidence to report:** reference used, objective conventions, parameter range tested, test cases, tolerances and convergence diagnostics, discrepancies and unresolved scientific risks. 
