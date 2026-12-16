# sans_sequencer
A python-qt application to control a SANS instrument and allow the dynamic control of data collection

## Autoreduction

The sequencer can ask a running [SANSAutoReducer](../SANSAutoReducer) to reduce each sample run as it is
recorded. It sends requests over the reducer's HTTP trigger API (`POST /reduce` with `wait=false`). The
sequence **never waits** for a reduction, and a reduction problem never stops or changes a measurement.

### Setting up (Run → Autoreduction settings…)

The settings are saved in the sequence file (`autoreduce`, schema v8).

* **Reducer URL** (default `http://127.0.0.1:8765`), **strategy** and **user file** (left empty, the reducer's
  default user file is used). *Test connection* calls `GET /health`.
* **Output folder:** the path as the reducer sees it; it is sent as `output_dir`. If the sequencer sees
  that folder under a different path, also set the **local output folder**, which is used to look for the
  output files. The **log folder** defaults to the local output folder.
* **Direct beam** can be one of:
  * a run number (or `XXXXXX-add`);
  * the TRANS run of a sample in this sequence (e.g. an empty beam position);
  * the reducer's default (`default_sample_direct` / `default_can_direct` in its settings). You must confirm
    that you have checked this default.
* **Backgrounds** not measured in this sequence: give their can SANS and can TRANS runs as a run number or as
  `XXXXXX-add`. Mantid resolves `123456-add` to `LARMOR00123456-add.nxs`, so the file must be in the
  reducer's raw data folder.
* **Timing:** poll interval, the delay before submitting (lets the run file be written) and the timeout.
* **Dry runs:** the first fake run number, and whether dry runs really submit requests (useful with the
  reducer's mock strategies).

### Which runs are used

A sample run is reduced only when all of these exist:

* **The sample SANS run.**
* **A sample TRANS run.** It is chosen in this order:
  1. the same measurement ID;
  2. otherwise the same temperature;
  3. otherwise wait for a planned same-temperature TRANS run;
  4. otherwise the latest TRANS run of the sample;
  5. otherwise wait for any planned TRANS run.
* **A direct beam.**

The can runs come from the sample's **background**:

* **Background measured in the sequence** (matched by sample ID or name): its SANS and TRANS runs are used.
  Until they have been recorded, the reduction waits.
* **Background listed in the settings:** the runs given there are used.
* **Background in neither place:** the reduction is blocked until you add it to the settings (then use
  *Run → Retry waiting reductions*).
* **No background:** no can is sent, so the reducer's own settings apply. The reducer currently has no default
  can run, which means **no can is subtracted**. These samples are reduced only after you confirm this.

### Before each run

When autoreduction is enabled, starting a run shows a check:

* whether the reducer is reachable, and whether its instrument and strategies match the sequence;
* every sample with its transmission, background and any problem;
* the confirmations for the default direct beam and default can.

From there you can start with or without autoreduction, open the settings, or cancel. Samples with problems do
not stop the sequence: they wait. A run continued after a crash is not interactive. It reuses the saved
confirmations and restores the reductions still in progress from the event log.

### Loops: adding runs

*Loop autoreduction…* (sequence editor toolbar and right-click menu, with a loop selected) sets how the runs of a loop are reduced:

* **each:** every run is reduced on its own (the default).
* **add runs:** the runs of each step over all iterations are added together and reduced once, when the loop
  ends.
* **cumulative add:** after each iteration, the runs measured so far are added together and reduced.

> **Proposed contract for the reducer's add-runs function, which is not implemented in SANSAutoReducer yet:**
> `sample_run` is the first run and `extra_params = {"add_runs": {"sample": ["5003", "5007", ...]}}`.
> `output_prefix` is `{INSTR}_{first}_add{n}_{tag}`, and the output goes to `{output_dir}/{INSTR}_{first}/`.

### Completion

The Reduction column of the sequence shows the state of each sample row: *waiting*, *needs input*,
*submitted*, *reducing*, *✔ reduced*, *? no output found*, *✖ failed* or *dry run*. The tooltip gives the
details and the output file.

A reduction counts as complete when the expected output file exists, newer than the request, in
`{output dir}/{INSTR}_{run}/{prefix}.h5` (or `.nxs`), and either the reducer reports the job completed or the
file size is stable between two polls. The other outcomes are:

* the reducer reports the job failed: *failed*;
* the reducer reports success but no file appears within 60 s: *no output found*;
* the timeout passes: *failed*.

### Replay log

Every request that is really sent is appended to `reduction_log_<sequence>.py` in the log folder. Dry runs use
`<sequence>_dryrun`. Events are also written to a `.jsonl` file, which is used for crash recovery. The `.py`
file is a runnable script that repeats the reductions:

```bash
python reduction_log_mysequence.py --print            # show the requests
python reduction_log_mysequence.py --only 5003 --wait # re-reduce one run and wait for the result
python reduction_log_mysequence.py --server http://host:8765
```

Edit the `OVERRIDES` dictionary at the top of the script (e.g. a corrected `can_run` or `user_file`) to change
every replayed request.
