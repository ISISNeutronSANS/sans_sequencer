"""Autoreduction settings, stored as plain data in Sequence.autoreduce."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, Optional

DEFAULT_SERVER_URL = "http://127.0.0.1:8765"
DEFAULT_STRATEGY = "standard_1d"

# Direct beam sources
DIRECT_RUN = "run"  # a run number (or XXXXXX-add) typed in by the user
DIRECT_SAMPLE = "sample"  # the TRANS run of a sample measured in this sequence
DIRECT_DEFAULT = "default"  # whatever the reducer's settings say (must be checked by the user)
DIRECT_SOURCES = (DIRECT_RUN, DIRECT_SAMPLE, DIRECT_DEFAULT)

# A run given by hand: a run number, or an added data file "XXXXXX-add" that
# Mantid finds as e.g. LARMOR00123456-add.nxs on its data search path.
_RUN_SPEC = re.compile(r"^\d+(-add)?$")


def normalize_run_spec(text: Any) -> str:
    """'  00123456 ' -> '123456', '123456-ADD' -> '123456-add', '' -> ''."""
    value = str(text if text is not None else "").strip()
    if not value:
        return ""
    added = value.lower().endswith("-add")
    digits = value[:-4] if added else value
    if digits.isdigit():
        digits = str(int(digits))
    return digits + ("-add" if added else "")


def is_valid_run_spec(text: Any) -> bool:
    return bool(_RUN_SPEC.match(normalize_run_spec(text)))


def run_spec_problem(text: Any, what: str, required: bool = True) -> Optional[str]:
    value = normalize_run_spec(text)
    if not value:
        return f"{what} is not set" if required else None
    if not _RUN_SPEC.match(value):
        return f"{what} {str(text).strip()!r} is not a run number or an added file XXXXXX-add"
    return None


@dataclass
class BackgroundSpec:
    """Can runs for a background that is not measured in this sequence."""

    can_sans: str = ""
    can_trans: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {"can_sans": self.can_sans, "can_trans": self.can_trans}


@dataclass
class AutoReduceSettings:
    enabled: bool = False
    server_url: str = DEFAULT_SERVER_URL
    strategy: str = DEFAULT_STRATEGY
    user_file: str = ""  # "" = the reducer's default user (mask) file
    # Where the reducer writes its output, as the *reducer* sees the path
    # (sent with every request, so the output location is known).
    output_dir: str = ""
    # The same folder as seen from this computer ("" = same as output_dir);
    # completion is detected by the output file appearing here.
    local_output_dir: str = ""
    # Folder of the replayable reduction log ("" = the local output folder).
    log_dir: str = ""
    direct_beam_source: str = DIRECT_DEFAULT
    direct_beam_run: str = ""
    direct_beam_sample_uuid: str = ""  # physical sample whose TRANS run is the direct beam
    # The user has checked the reducer's default direct beam / default can
    # (set in the pre-run check; reset whenever the related settings change).
    direct_beam_confirmed: bool = False
    default_can_confirmed: bool = False
    # Background name -> can runs, for backgrounds not measured in the sequence.
    backgrounds: Dict[str, BackgroundSpec] = field(default_factory=dict)
    poll_seconds: float = 10.0
    # Wait this long after a run ends before submitting (the data file must be
    # written / archived first).
    submit_delay_seconds: float = 60.0
    # A reduction that fails because a data file was not found (e.g. not yet
    # copied to the archive) is resubmitted this many times, this long apart.
    retry_missing_attempts: int = 5
    retry_missing_seconds: float = 60.0
    # A reduction that has produced no output after this long is marked failed.
    timeout_seconds: float = 3600.0
    # Dry runs: number the simulated runs from here and, if submit_dry_runs,
    # really send them (use a mock strategy); otherwise only show what would be sent.
    dry_run_first_run: int = 1
    submit_dry_runs: bool = False

    # ------------------------------------------------------------ conversion

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "AutoReduceSettings":
        data = dict(data or {})
        names = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in names and k != "backgrounds"}
        settings = cls(**values)
        settings.backgrounds = {}
        for name, spec in (data.get("backgrounds") or {}).items():
            if isinstance(spec, dict):
                settings.backgrounds[str(name)] = BackgroundSpec(
                    normalize_run_spec(spec.get("can_sans")), normalize_run_spec(spec.get("can_trans"))
                )
        if settings.direct_beam_source not in DIRECT_SOURCES:
            settings.direct_beam_source = DIRECT_DEFAULT
        settings.enabled = bool(settings.enabled)
        settings.poll_seconds = max(1.0, float(settings.poll_seconds or 10.0))
        settings.submit_delay_seconds = max(0.0, float(settings.submit_delay_seconds or 0.0))
        settings.timeout_seconds = max(60.0, float(settings.timeout_seconds or 3600.0))
        settings.retry_missing_attempts = max(0, int(settings.retry_missing_attempts or 0))
        settings.retry_missing_seconds = max(5.0, float(settings.retry_missing_seconds or 60.0))
        settings.dry_run_first_run = max(1, int(settings.dry_run_first_run or 1))
        return settings

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["backgrounds"] = {k: v.to_dict() for k, v in self.backgrounds.items()}
        return data

    # ------------------------------------------------------------- helpers

    @property
    def local_dir(self) -> str:
        return self.local_output_dir.strip() or self.output_dir.strip()

    @property
    def log_folder(self) -> str:
        return self.log_dir.strip() or self.local_dir

    def background_spec(self, name: str) -> Optional[BackgroundSpec]:
        spec = self.backgrounds.get(name) if name else None
        if spec is None and name:
            lowered = name.strip().lower()
            for key, value in self.backgrounds.items():
                if key.strip().lower() == lowered:
                    spec = value
                    break
        return spec if spec is not None and spec.can_sans else None
