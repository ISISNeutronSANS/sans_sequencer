"""Autoreduction: hand finished SANS runs to the SANSAutoReducer service.

Qt-free so it can be tested on its own:

  config   -- AutoReduceSettings (stored in the sequence document, schema v8)
  planner  -- turns recorded runs into reduction requests (pairing each SANS
              run with its transmission, the direct beam and the can of the
              sample's background; adding runs over loop iterations)
  client   -- minimal HTTP client for the reducer's IPC API
  logfile  -- replayable log of every reduction request (a runnable script)
  manager  -- submits requests in the background and watches for the output
              files, never blocking the measurement
"""
