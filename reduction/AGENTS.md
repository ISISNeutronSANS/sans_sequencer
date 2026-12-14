# Data reduction: component instructions

Applies to ingestion, calibration, correction, normalisation and data reduction in this directory. Also follow the root `AGENTS.md`.

- Never silently overwrite raw measurements. Preserve links to original inputs and the sequence of processing steps.
- Track relevant instrument configuration, calibration identifiers, masks, backgrounds, normalisation and correction settings.
- Maintain explicit units, coordinate conventions, array dimensions, binning and uncertainty propagation.
- Handle missing, invalid or mismatched metadata explicitly; do not invent calibration values or silently substitute defaults.
- Test with small representative datasets, including metadata.
- Ensure outputs contain enough provenance to reproduce the reduction; avoid adding large experimental binaries without following data policy.

**Evidence to report:** input fixture/provenance, correction sequence, expected outputs, uncertainty checks and calibration assumptions.
