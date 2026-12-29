"""Settings management for Solio solver configuration."""

from typing import Any

import yaml

from .config import PROJECT_ROOT

NUMBERS = {"timeout": (30, 7200), "horizon_weeks": (1, 19), "decision_disruption_probability": (0, 1), "risk_preference": (-1, 1)}
KNOWN = [*NUMBERS, "preset", "save_projections"]


class SettingsError(Exception):
    """solver_settings.yaml can't be used as it is."""


def check(settings: Any) -> dict[str, Any]:
    """A mistake must stop the run: a plan made with other settings looks normal. A setting that is left out stays as Solio has it."""
    if not isinstance(settings, dict):
        raise SettingsError("solver_settings.yaml should have lines like \"horizon_weeks: 12\"")
    for key, value in settings.items():
        if key not in KNOWN:
            raise SettingsError(f"unknown setting in solver_settings.yaml: {key} (known: {', '.join(KNOWN)})")
        if value is None:
            continue
        if key in NUMBERS:
            low, high = NUMBERS[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise SettingsError(f"{key} in solver_settings.yaml must be a number from {low} to {high}, not {value}")
        elif not isinstance(value, bool if key == "save_projections" else str):
            raise SettingsError(f"{key} in solver_settings.yaml has an unexpected value: {value}")
    return settings


def load_solver_settings(verbose: bool = True) -> dict[str, Any]:
    """The settings in solver_settings.yaml, or the defaults when there is no such file. Raises SettingsError if it has a mistake."""
    file = PROJECT_ROOT / "solver_settings.yaml"
    if not file.exists():
        if verbose:
            print(f"Settings file not found: {file}\nUsing default settings")
        return get_default_settings()
    try:
        settings = yaml.safe_load(file.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as e:
        where = f" (line {e.problem_mark.line + 1})" if getattr(e, "problem_mark", None) else ""
        raise SettingsError(f"solver_settings.yaml could not be read{where}") from e
    if verbose:
        print(f"Loaded settings from: {file}")
    return check(settings) if settings else get_default_settings()


def get_default_settings() -> dict[str, Any]:
    """Defaults used when solver_settings.yaml is missing."""
    return {
        "timeout": 600,
        "horizon_weeks": 10,
        "preset": None,
        "decision_disruption_probability": 0.5,
        "risk_preference": 0.0,
    }


def main():
    """`solio-settings`: show the settings in solver_settings.yaml."""
    try:
        settings = load_solver_settings()
    except SettingsError as e:
        raise SystemExit(f"ERROR: {e}") from None
    print("\nCurrent Settings:")
    print(yaml.dump(settings, default_flow_style=False, sort_keys=False))


if __name__ == "__main__":
    main()
