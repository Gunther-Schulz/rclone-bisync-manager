import yaml
import logging
import os
import difflib
import hashlib
import re
import time
from croniter import croniter
from pathlib import Path
from typing import Dict, Any, Optional
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from rclone_bisync_manager.logging_utils import log_message, log_error
from rclone_bisync_manager.env_helpers import env_dir, switched_on, withheld


def _xdg_base(key: str, fallback_path: str) -> str:
    """Return XDG env value or expanded fallback. Treats empty/unset as use fallback (XDG spec)."""
    return os.path.expanduser(env_dir(key, fallback_path))


def get_state_dir() -> str:
    return os.path.join(_xdg_base('XDG_STATE_HOME', '~/.local/state'), 'rclone-bisync-manager')


# rclone's options can be written with - or with _. Reading the config turns every name into the form with _
# (one_spelling), so all code after it compares plain names. Only what goes to rclone gets its - back.

# Options that decide which files rclone sees. A changed one drops files out of its listings, which bisync
# takes for deletions. Beginnings of names: `exclude` stands for `exclude_from` too, `filter` for `filters_file`.
FILTERS = ('exclude', 'include', 'filter', 'files_from', 'min_size', 'max_size', 'min_age', 'max_age',
           'hash_filter', 'metadata_exclude', 'metadata_include', 'metadata_filter', 'ignore_case', 'max_depth')
NO_FILTERS = ('ignore_case_sync',)
# Those that can hide a file on one side only: names are the same on both; size, age and a marker file are not.
CROSSING_FILTERS = ('min_', 'max_size', 'max_age', 'hash_filter', 'metadata_exclude', 'metadata_include',
                    'metadata_filter', 'exclude_if_present')


def one_spelling(options: Dict[str, Any]) -> Dict[str, Any]:
    result, written = {}, {}
    for key, value in options.items():
        name = str(key).replace('-', '_')
        if name in result:
            # rclone would use the last one, or both, depending on the option.
            raise ValueError(f"'{written[name]}' and '{key}' are the same option. Keep one of the two lines.")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_]*", name):
            # `resync-mode=path1` would reach rclone past every check of a name.
            raise ValueError(f"'{key}' is no name of an option. Write the name, a colon, and then the value, like max_delete: 5")
        result[name], written[name] = value, key
    return result


def is_filter(name) -> bool:
    return name.startswith(FILTERS) and name not in NO_FILTERS


def crossing_filters(*option_groups) -> list:
    return sorted({n for group in option_groups for n in (group or {}) if n.startswith(CROSSING_FILTERS)})


def filter_variables() -> list:
    """rclone's variables that decide which files it sees, as it goes by them beside the options of the config."""
    return sorted(n for n, v in os.environ.items() if n.startswith("RCLONE_") and v != "" and is_filter(n[len("RCLONE_"):].lower())
                  and not (n == "RCLONE_IGNORE_CASE" and not switched_on(v)))


def undoes_a_guard(name, value) -> bool:
    """Options that no run gets: they delete past max_delete or without a reason, switch it off, or sync nothing and call it a good run."""
    return name in ('delete_excluded', 'force', 'compare_dest') or name == 'check_sync' and str(value).strip().lower() == 'only'


def options_for(operation: str, general, job) -> Dict[str, Any]:
    """All options of a job's 'bisync' or 'resync' run; the most specific wins. `general` is the config or a
    SyncContext. The exclusion_rules_file is rclone's filters_file and wins over one among the options."""
    group = f'{operation}_options'
    merged = {**general.rclone_options, **getattr(general, group), **job.rclone_options, **getattr(job, group)}
    if operation == 'bisync':
        merged.pop('resync_mode', None)     # rclone resyncs whenever it is given one: every run would undo what was changed since
    if general.exclusion_rules_file:
        # Not --exclude-from: bisync hashes the filters file and aborts if it changed without a resync.
        merged['filters_file'] = general.exclusion_rules_file
    return {k: v for k, v in merged.items() if not undoes_a_guard(k, v)}


def get_default_config_file() -> str:
    """Return default config file path (same as CLI; used by tray for --config default)."""
    return os.path.join(
        _xdg_base('XDG_CONFIG_HOME', '~/.config'), 'rclone-bisync-manager', 'config.yaml')


# What pydantic calls the kinds of values, for somebody who writes a config file.
_EXPECTED = {"string_type": "has to be one text; put it in quotes", "bool_parsing": "has to be true or false", "bool_type": "has to be true or false",
             "dict_type": "has to be a list of settings below it, each set in further with a colon, like max_delete: 20",
             "int_parsing": "has to be a whole number", "int_type": "has to be a whole number", "missing": "is missing",
             "path_type": "has to be the path of a folder"}


def _written_twice(text):
    """YAML lets the last of two entries of the same name win without a word: a job is not synced any more, a max_delete is another one."""
    def look(node, path):
        if isinstance(node, yaml.SequenceNode):
            return next((found for n in node.value for found in [look(n, path)] if found), None)
        if not isinstance(node, yaml.MappingNode):
            return None
        lines = {}
        for k, v in node.value:
            name = str(k.value)
            if name in lines and name != "<<":
                job = path == ["sync_jobs"]
                what = f"the job {name}" if job else name + (f" of {' / '.join(path)}" if path else "")
                return (f"Line {k.start_mark.line + 1}: {what} stands there a second time, the first is in line {lines[name]}. Only the last one would "
                        f"count. " + ("Give one of them another name." if job else "Put all jobs below one." if name == "sync_jobs" else "Keep one of them."))
            lines[name] = k.start_mark.line + 1
            found = look(v, [*path, name])
            if found:
                return found
        return None
    return look(yaml.compose(text, Loader=yaml.SafeLoader), [])


def _and(words):
    return " and ".join(x for x in (", ".join(words[:-1]), words[-1]) if x)


def _unknown(name, known):
    near = difflib.get_close_matches(name, [k for k in known if k not in ("force_operation",)], 1)
    return f"There is no setting called {name}" + (f". Did you mean {near[0]}?" if near else "")


def _in_words(error, known):
    """One finding of pydantic: the setting first, then what is the matter with it."""
    field = ".".join(str(x) for x in error.get("loc") or ())
    kind, said = error.get("type", ""), str(error.get("msg", "")).removeprefix("Value error, ")
    if kind == "extra_forbidden":
        return _unknown(field, known)
    if kind == "value_error":           # our own words; those about the jobs name the job
        return said if field in ("", "sync_jobs") else f"{field}: {said}"
    return f"{field} {_EXPECTED[kind]}" if kind in _EXPECTED else f"{field}: {said}"


class OptionsValidatorMixin(BaseModel):
    rclone_options: Dict[str, Any] = Field(default_factory=dict)
    bisync_options: Dict[str, Any] = Field(default_factory=dict)
    resync_options: Dict[str, Any] = Field(default_factory=dict)

    @field_validator('rclone_options', 'bisync_options', 'resync_options')
    @classmethod
    def validate_options(cls, v, info):
        v = one_spelling(v)
        invalid_keys = v.keys() & {'resync', 'bisync', 'log_file'}
        if invalid_keys:
            field_name = getattr(info, 'field_name', 'options')
            raise ValueError(
                f"The following keys are not allowed in {field_name}: {', '.join(invalid_keys)}"
            )
        return v


class SyncJobConfig(OptionsValidatorMixin):
    local: str
    rclone_remote: str
    remote: str
    schedule: Optional[str] = None  # optional: omit for manual-only (Sync now) jobs
    active: bool = Field(default=True)
    dry_run: bool = Field(default=False)
    force_resync: bool = Field(default=False)
    force_operation: bool = Field(default=False)

    @field_validator('rclone_remote')
    @classmethod
    def validate_remote(cls, v):
        if v.endswith(":"):       # `rclone listremotes` shows it so
            raise ValueError(f"write the name without the colon at the end: {v.rstrip(':')}. With it the files would go to a folder whose name begins with a "
                             f"colon. If this job was synced that way before, its files are in that folder in the cloud.")
        return v

    @model_validator(mode='after')
    def validate_folder(self):
        if self.remote.startswith(f"{self.rclone_remote}:"):
            raise ValueError(f"remote is the folder alone, without the name of the cloud: {self.remote[len(self.rclone_remote) + 1:]!r}. As it stands the "
                             f"files would go to a folder called {self.remote!r}.")
        return self

    @field_validator('schedule')
    @classmethod
    def validate_cron(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        try:
            if len(v.split()) > 5:      # croniter takes a sixth one for seconds: a run each second
                raise ValueError
            croniter(v)
        except ValueError as e:
            raise ValueError(
                f"{str(v)!r} is no time this program knows. A schedule has five parts: minute, hour, day, month, weekday. "
                f'"30 7 * * *" is every day at 7:30, "0 * * * *" every hour, "0 18 * * 1-5" at 18:00 from Monday '
                f'to Friday.')
        return v.strip() or None


class ConfigSchema(OptionsValidatorMixin):
    # Base path for local files to be synced
    local_base_path: Path

    @field_validator('local_base_path')
    @classmethod
    def validate_base(cls, v):
        # Missing is no error: the drive may not be mounted yet. Refusing the config then kept the daemon
        # from starting, or from running again once the drive was back. Each job checks it before a run.
        if v.exists() and not v.is_dir():
            raise ValueError(f"{v} is not a directory")
        if not v.exists():
            log_message(f"local_base_path {v} is not there. No job runs until it is.", logging.WARNING)
        return v

    # Path to exclusion rules file (optional)
    exclusion_rules_file: Optional[str] = None

    @field_validator('exclusion_rules_file')
    @classmethod
    def validate_filter_rules(cls, v):
        """Every rule must be an rclone filter rule: '- pattern' to exclude, '+ pattern' to include.

        The file is passed to rclone as --filters-file (which bisync hashes, so it can abort when
        the filters change instead of deleting the newly-excluded files). Earlier versions passed
        it as --exclude-from, where a bare pattern like `*.tmp` was valid. rclone would reject
        such a line at sync time; catching it here instead says exactly what to change.
        """
        if not v or not os.path.exists(v):
            return v
        try:
            with open(v, 'r', encoding='utf-8', errors='replace') as f:
                lines = f.readlines()
        except OSError:
            return v

        bad = [
            (n, line.strip())
            for n, line in enumerate(lines, 1)
            if line.strip() and not line.lstrip().startswith(('#', ';', '+', '-', '!'))
        ]
        if bad:
            listing = "; ".join(f"line {n}: {text!r}" for n, text in bad[:5])
            example = bad[0][1]
            raise ValueError(
                f"{v} is not a valid rclone filters file. Every rule must start with '-' (exclude) "
                f"or '+' (include). Offending {listing}. Prefix each pattern with '- ', e.g. "
                f"'- {example}' instead of '{example}'."
            )
        return v

    # CPU usage limit as a percentage
    max_cpu_usage_percent: int = Field(default=100, ge=0, le=100)

    # Whether to redirect rclone log output
    redirect_rclone_log_output: bool = False

    # Whether to run missed jobs
    run_missed_jobs: bool = False

    # Sync every active job once when the daemon starts. This is how you deliberately kick
    # off a brand-new job's first (full, expensive) resync. Defaults off: it was previously
    # declared but never read, so no existing config relies on the old True.
    run_initial_sync_on_startup: bool = False

    # Sync job configurations
    sync_jobs: Dict[str, SyncJobConfig]

    # Whether to run in dry-run mode
    dry_run: bool = False

    # Path to log file
    log_file_path: str = Field(default_factory=lambda: os.path.join(
        _xdg_base('XDG_STATE_HOME', '~/.local/state'),
        'rclone-bisync-manager',
        'logs',
        'rclone-bisync-manager.log'
    ))

    # Optional log rotation: max size in megabytes before rotation, number of backup files (None = use code defaults)
    log_rotation_max_mb: Optional[int] = Field(None, gt=0)
    log_rotation_backup_count: Optional[int] = Field(None, ge=0)

    model_config = ConfigDict(extra='forbid')

    @model_validator(mode='after')
    def validate_local_paths_stay_inside_base(self):
        """A job's `local` must resolve to somewhere inside local_base_path.

        The full path is os.path.join(local_base_path, local), and os.path.join DISCARDS the base
        when the second part is absolute -- so `local: /etc` silently resolved to /etc, which the
        daemon would then create if missing and bisync two-way against. `..` traversal escaped the
        same way. Both were accepted without a word.
        """
        base = os.path.realpath(str(self.local_base_path))
        for job_key, job in self.sync_jobs.items():
            if os.path.isabs(job.local):
                raise ValueError(
                    f"sync_jobs.{job_key}.local must be relative to local_base_path, "
                    f"but is the absolute path '{job.local}'."
                )
            resolved = os.path.realpath(os.path.join(base, job.local))
            if resolved != base and not resolved.startswith(base + os.sep):
                raise ValueError(
                    f"sync_jobs.{job_key}.local ('{job.local}') resolves to '{resolved}', which is "
                    f"outside local_base_path ('{base}')."
                )
        return self

    @field_validator('log_rotation_max_mb', 'log_rotation_backup_count', mode='before')
    @classmethod
    def coerce_optional_int(cls, v):
        """Coerce empty string or invalid to None so YAML with '' or missing key loads correctly."""
        if v is None or v == '':
            return None
        if isinstance(v, str) and not v.strip():
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    @field_validator('sync_jobs', mode='before')
    @classmethod
    def validate_sync_jobs(cls, v):
        if v is None:
            raise ValueError(
                "There is no job below sync_jobs yet. It needs at least one.")
        if not isinstance(v, dict):
            raise ValueError(
                "Below sync_jobs each job has to begin with its name and a colon, like docs:")

        validated_jobs = {}
        errors = []

        for key, job in v.items():
            if not isinstance(key, str):
                errors.append(f"The name of the job {key} has to stand in quotes: \"{key}\"")
                continue
            if not isinstance(job, dict):
                errors.append(f"Job '{key}': below its name its settings have to stand, set in further, like local: Documents")
                continue

            try:
                # Check for required keys (schedule is optional: omit for manual-only jobs)
                required_keys = {'local', 'rclone_remote', 'remote'}
                missing_keys = required_keys - set(job.keys())
                if missing_keys:
                    errors.append(f"Job '{key}': {_and(sorted(missing_keys))} {'is' if len(missing_keys) == 1 else 'are'} missing")

                # Check for invalid keys
                allowed_keys = set(SyncJobConfig.model_fields.keys())
                invalid_keys = set(job.keys()) - allowed_keys
                if invalid_keys:
                    errors += [f"Job '{key}': t{_unknown(k, allowed_keys)[1:]}" for k in sorted(map(str, invalid_keys))]

                if not missing_keys and not invalid_keys:
                    validated_jobs[key] = SyncJobConfig(**job)
            except ValidationError as e:
                for error in e.errors():
                    errors.append(f"Job '{key}': {_in_words(error, allowed_keys)}")

        if errors:
            raise ValueError("\n".join(errors))

        if not validated_jobs:
            raise ValueError(
                "There is no job below sync_jobs yet. It needs at least one.")

        return validated_jobs


class LogStatePersistence:
    """Holds mutable log state (last_log_position, hash_warnings). Config owns one and exposes via properties."""
    __slots__ = ('last_log_position', 'hash_warnings')

    def __init__(self):
        self.last_log_position = 0
        self.hash_warnings = {}


class Config:
    def __init__(self):
        self.default_config_file = os.path.join(
            _xdg_base('XDG_CONFIG_HOME', '~/.config'), 'rclone-bisync-manager', 'config.yaml')
        self.config_file = self.default_config_file
        self.warnings = []
        self._config = None
        self.args = None
        self._init_file_paths()
        self._init_logging_paths()
        self.console_log = False
        self.specific_sync_jobs = None
        self.force_operation = False
        self.daemon_mode = False
        self.status_file_path = {}
        self._log_state = LogStatePersistence()
        self.config_changed_on_disk = False
        self.last_config_stat = None
        self.in_force = None        # the text of the settings in use
        self.tried = None           # the content that was read last

    @property
    def _last_log_position(self):
        return self._log_state.last_log_position

    @_last_log_position.setter
    def _last_log_position(self, value):
        self._log_state.last_log_position = value

    @property
    def hash_warnings(self):
        return self._log_state.hash_warnings

    def _init_file_paths(self):
        self.cache_dir = os.path.join(
            _xdg_base('XDG_CACHE_HOME', '~/.cache'), 'rclone-bisync-manager')
        self.rclone_test_file_name = "RCLONE_TEST"

    def _init_logging_paths(self):
        self.default_log_dir = os.path.join(
            _xdg_base('XDG_STATE_HOME', '~/.local/state'), 'rclone-bisync-manager', 'logs')
        self.log_file_path = os.path.join(
            self.default_log_dir, 'rclone-bisync-manager.log')
        self.log_rotation_max_mb = None
        self.log_rotation_backup_count = None

    def set_config_file(self, config_file):
        self.config_file = os.path.expanduser(config_file)
        self._init_file_paths()
        # Only reset logging paths when config not yet loaded; otherwise keep YAML values.
        if self._config is None:
            self._init_logging_paths()

    def initialize_config(self, args):
        self.args = args
        if hasattr(args, 'config') and args.config:
            self.set_config_file(args.config)
        self._update_internal_fields(args)

    def load_and_validate_config(self, args):
        self.args = args
        if not os.path.exists(self.config_file):
            raise FileNotFoundError(
                f"Configuration file not found: {self.config_file}")

        try:
            with open(self.config_file, 'rb') as f:
                raw = f.read()
            self.tried = hashlib.sha256(raw).digest()
            self.last_config_stat = None        # look anew
            text = raw.decode('utf-8', errors='replace')
            config_data = yaml.safe_load(text)
            twice = _written_twice(text)
        except yaml.YAMLError as e:
            mark = getattr(e, "problem_mark", None)      # in one line: a start that fails tells only that
            said = ", ".join(x for x in (getattr(e, "context", None), getattr(e, "problem", None)) if x) or str(e)
            line = raw.decode("utf-8", errors="replace").splitlines()[mark.line:mark.line + 1] if mark else []
            tab = "'\\t'" in said
            if tab:
                said = "there is a tab in this line. Put spaces in its place"
            error_message = (f"The config file cannot be read{f', line {mark.line + 1}' if mark else ''}"
                             f"{f' ({line[0].strip()[:80]})' if line and line[0].strip() else ''}: {said}." + ("" if tab else " Often the line before it is the wrong one."))
            log_error(error_message)
            raise ValueError(error_message)

        if twice:
            log_error(twice)
            raise ValueError(twice)
        if config_data is None:
            raise ValueError(f"The config file is empty: {self.config_file}")
        if not isinstance(config_data, dict):
            raise ValueError(f"The config file holds no settings, but only: {str(config_data)[:80]}")

        self.warnings, before = [], self.warnings
        # Before the merge: the command line sets the same keys.
        self._warn_about_dead_options(config_data)

        # Merge CLI arguments into config_data
        self._merge_cli_args(config_data, args)

        try:
            new_config = ConfigSchema(**config_data)

            if self._config != new_config:
                self._config = new_config
                log_message("Configuration loaded and validated successfully.")
            # Sync logging-related attributes from schema to wrapper so logging_utils and callers use YAML values.
            self.log_file_path = self._config.log_file_path
            self.log_rotation_max_mb = getattr(self._config, "log_rotation_max_mb", None)
            self.log_rotation_backup_count = getattr(self._config, "log_rotation_backup_count", None)
        except ValidationError as e:
            self.warnings = before          # of the settings that go on
            error_message = self._format_validation_errors(e)
            log_error(f"Configuration on disk is invalid: {error_message}")
            raise ValueError(error_message)

        self.in_force = raw.decode('utf-8', errors='replace')
        self._warn_about_options_not_passed_on()
        self._warn_about_crossing_filters()
        self._warn_about_shared_folders()
        self._populate_status_file_paths()
        self._update_internal_fields(args)

    def not_in_force(self, most=4):
        """The lines of the file on the disk that differ from the settings in use, for the user."""
        try:
            with open(self.config_file, encoding='utf-8', errors='replace') as f:
                new = f.read().splitlines()
        except OSError:
            return []
        old = (self.in_force or "").splitlines()
        found = []
        for what, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if what != "equal":
                found += [f"line {n + 1}: {new[n].strip()[:80]}" for n in range(c, d) if new[n].strip()]
                gone = [line.strip()[:80] for line in old[a:b] if line.strip()]
                if c == d and gone:
                    found.append(f"taken out: {gone[0]}" + (f" (and {len(gone) - 1} more lines below it)" if len(gone) > 2 else
                                                            " (and the line below it)" if len(gone) == 2 else ""))
                elif c != d:        # a job that was taken out beside another change
                    found += [f"taken out: {x}" for x in gone if x.endswith(":") and x not in map(str.strip, new)]
        return found[:most] + ([f"and {len(found) - most} more"] if len(found) > most else [])

    def _warn_about_dead_options(self, config_data):
        jobs = (config_data or {}).get('sync_jobs') if isinstance(config_data, dict) else None
        for key, job in (jobs.items() if isinstance(jobs, dict) else ()):
            for option, instead in (('force_resync', f"`sync {key} --resync`"),
                                    ('force_operation', f"`sync {key} --force-bisync`")):
                if isinstance(job, dict) and job.get(option):
                    self._warn(f"Job {key}: `{option}` in the config does nothing; use {instead} for a single run.")

    def _warn_about_options_not_passed_on(self):
        c = self._config
        for owner, of in [(c, ""), *((job, f" of job {key}") for key, job in c.sync_jobs.items())]:
            for group in ('rclone_options', 'bisync_options', 'resync_options'):
                options, where = getattr(owner, group), f"in the {group}{of}"
                if 'resync_mode' in options and group == 'bisync_options':
                    self._warn(f"`resync_mode` {where} does nothing; it belongs into the resync_options.")
                elif 'resync_mode' in options and group == 'rclone_options':
                    self._warn(f"`resync_mode` {where} counts for resyncs only. Up to 0.4.0b6 it made every run a resync, which undid changes and "
                               f"brought deleted files back; now deletions are carried over. Put it into the resync_options, and this message goes.")
                if switched_on(options.get('delete_excluded', False)):
                    self._warn(f"`delete_excluded` {where} is not passed on to rclone: it deletes files on both sides, past max_delete.")
                if switched_on(options.get('force', False)):
                    self._warn(f"`force` {where} is not passed on to rclone: it switches max_delete off. For a single run: `sync JOB --force-bisync`.")
                if switched_on(options.get('compare_dest', False)):
                    self._warn(f"`compare_dest` {where} is not passed on to rclone: a new file that lies in that folder too is deleted where it was made. "
                               f"Such files may wait for that already: resync this job once before its next run.")
                if undoes_a_guard('check_sync', options.get('check_sync')):
                    self._warn(f"`check_sync: only` {where} is not passed on to rclone: it compares only and syncs nothing.")
        for name, does in withheld().items():
            if name in ("RCLONE_RESYNC_MODE", "RCLONE_CHECK_SYNC", "RCLONE_COMPARE_DEST") or switched_on(os.environ[name]):
                self._warn(f"{name} is set in the environment. It is not passed on to rclone: it {does}.")
        if switched_on(os.environ.get("RCLONE_DRY_RUN", "")):
            self._warn("RCLONE_DRY_RUN is set in the environment: every job is a dry run, nothing is synced.")

    def _warn_about_crossing_filters(self):
        c = self._config
        for key, job in c.sync_jobs.items():
            found = crossing_filters(c.rclone_options, c.bisync_options, c.resync_options,
                                     job.rclone_options, job.bisync_options, job.resync_options,
                                     {n[len("RCLONE_"):].lower(): None for n in filter_variables()})
            if found:
                self._warn(
                    f"Job {key} filters by {', '.join(found)}. A file that crosses such a limit (or has the marker file on one side only) counts as "
                    f"deleted for rclone: it can be deleted on the other side, or be overwritten by the other "
                    f"side's version, without a copy. Filter by name (exclude) where you can.")

    def _warn(self, text):
        self.warnings.append(text)
        log_message(text, logging.WARNING)

    def _warn_about_shared_folders(self):
        """Two jobs with one folder in common: the files of the one get into the other."""
        c, seen = self._config, []
        for key, job in c.sync_jobs.items():
            if not job.active:
                continue
            here = os.path.normpath(os.path.join(str(c.local_base_path), job.local)) + "/"
            there = f"{job.rclone_remote}:" + (os.path.normpath(job.remote).lstrip("./") + "/").lstrip("/")
            for other, its_here, its_there in seen:
                for mine, its in ((here, its_here), (there, its_there)):
                    if mine.startswith(its) or its.startswith(mine):
                        self._warn(f"The jobs {other} and {key} have a folder in common: " + (mine[:-1] or mine) + (f" and {its[:-1] or its}, one inside the other" if mine != its else "")
                                   + ". The files of one get into the other job too. Give each job folders of its own.")
            seen.append((key, here, there))

    def _merge_cli_args(self, config_data, args):
        # -d can only turn dry-run ON. Assigning it unconditionally overwrote `dry_run: true`
        # from the config with False on every invocation without -d, so a user who asked for a
        # dry run in config.yaml silently got a real, deleting bisync.
        if getattr(args, 'dry_run', False):
            config_data['dry_run'] = True

        config_data.setdefault('sync_jobs', {})
        sync_jobs = config_data['sync_jobs']
        # Override sync job options
        if hasattr(args, 'specific_sync_jobs') and args.specific_sync_jobs:
            for job_key in args.specific_sync_jobs:
                if job_key in sync_jobs:
                    sync_jobs[job_key]['active'] = True

        resync_list = getattr(args, 'resync', None) or []
        if resync_list:
            for job_key in resync_list:
                if job_key in sync_jobs:
                    sync_jobs[job_key]['force_resync'] = True

        force_bisync_or_op = getattr(args, 'force_operation', False) or getattr(args, 'force_bisync', False)
        if force_bisync_or_op:
            # Scope to the jobs named on the command line. This used to force EVERY job in the
            # config, so `sync one-job --force-bisync` disabled the delete guard on all of them.
            named = [k for k in (getattr(args, 'sync_jobs', None) or []) if k in sync_jobs]
            for job_key in (named or sync_jobs):
                sync_jobs[job_key]['force_operation'] = True

    def _update_internal_fields(self, args):
        self.console_log = getattr(args, 'console_log', False)
        self.specific_sync_jobs = args.sync_jobs if hasattr(
            args, 'sync_jobs') else None
        self.force_operation = args.force_bisync if hasattr(
            args, 'force_bisync') else False
        self.daemon_mode = getattr(args, 'command', None) == 'daemon'

    def _format_validation_errors(self, e):
        error_messages = []
        for error in e.errors():
            error_messages.append(_in_words(error, set(ConfigSchema.model_fields)))
        return "\n".join(error_messages)

    def _populate_status_file_paths(self):
        for job_key in self._config.sync_jobs.keys():
            self.status_file_path[job_key] = self.get_status_file_path(job_key)

    def get_status_file_path(self, job_key):
        if job_key in self.status_file_path:
            return self.status_file_path[job_key]
        else:
            local_path = self._config.sync_jobs[job_key].local
            remote_path = f"{self._config.sync_jobs[job_key].rclone_remote}:{self._config.sync_jobs[job_key].remote}"
            unique_id = hashlib.md5(f"{job_key}:{local_path}:{remote_path}".encode()).hexdigest()
            return os.path.join(self.cache_dir, f'{unique_id}.status')

    def check_config_changed(self):
        """Is there something else in the file than what was read last? A date alone says nothing: a touched file is the same,
        and an older one put back is not."""
        try:
            s = os.stat(self.config_file)
            now = (s.st_mtime_ns, s.st_size, s.st_ino)
            if now == self.last_config_stat:
                return
            with open(self.config_file, 'rb') as f:
                found = hashlib.sha256(f.read()).digest()
        except OSError:
            return
        self.last_config_stat = now
        self.config_changed_on_disk = self.tried is not None and found != self.tried

    def reset_config_changed_flag(self):
        self.config_changed_on_disk = False
        self.last_config_stat = None

    def settled_change(self):
        """Another content than the one tried last, not touched for a moment: an editor may still be writing."""
        try:
            return self.config_changed_on_disk and time.time() - os.path.getmtime(self.config_file) > 3
        except OSError:
            return False


# Mutable ref so main/daemon can inject config; no module-level config name (see get_config/set_config)
_config_ref = [None]


def get_config():
    """Return current config instance; creates one on first use if not set (e.g. tests)."""
    if _config_ref[0] is None:
        _config_ref[0] = Config()
    return _config_ref[0]


def set_config(c):
    """Set current config instance (e.g. for tests or explicit injection). Main uses get_config() so the ref is set on first use."""
    _config_ref[0] = c


def signal_handler(signum, frame):
    from rclone_bisync_manager.daemon_state import daemon_state
    if daemon_state is not None:
        daemon_state.running = False
        daemon_state.shutting_down = True
        log_message('SIGINT or SIGTERM received. Initiating graceful shutdown.')
        if getattr(daemon_state, 'lock_fd', None) is not None:
            try:
                import fcntl
                fcntl.lockf(daemon_state.lock_fd, fcntl.LOCK_UN)
                os.close(daemon_state.lock_fd)
            except (OSError, IOError):
                pass
            daemon_state.lock_fd = None
