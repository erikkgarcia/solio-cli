"""Settings management for Solio solver configuration."""

from pathlib import Path
from typing import Any

import yaml

from .config import PROJECT_ROOT


def load_solver_settings(verbose: bool = True) -> dict[str, Any]:
    """
    Load solver settings from solver_settings.yaml.
    
    Args:
        verbose: If True, print status messages about loading settings.
    
    Returns:
        Dictionary containing solver configuration.
        Returns default settings if file doesn't exist.
    """
    settings_file = PROJECT_ROOT / "solver_settings.yaml"
    
    if not settings_file.exists():
        if verbose:
            print(f"Settings file not found: {settings_file}")
            print("Using default settings")
        return get_default_settings()
    
    try:
        with open(settings_file, "r", encoding="utf-8") as f:
            settings = yaml.safe_load(f)
        
        if verbose:
            print(f"Loaded settings from: {settings_file}")
        return settings or get_default_settings()
    
    except Exception as e:
        if verbose:
            print(f"Error loading settings: {e}")
            print("Using default settings")
        return get_default_settings()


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
    settings = load_solver_settings()
    print("\nCurrent Settings:")
    print(yaml.dump(settings, default_flow_style=False, sort_keys=False))


if __name__ == "__main__":
    main()
