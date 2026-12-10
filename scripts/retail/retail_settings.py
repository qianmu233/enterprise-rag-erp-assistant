"""Read project-local retail settings with process environment overrides."""
import os


def settings(file):
    values = {key: value for row in file.read_text(encoding="utf-8-sig").splitlines()
              if row and not row.startswith("#") for key, value in [row.split("=", 1)]}
    values.update(os.environ)
    return values
