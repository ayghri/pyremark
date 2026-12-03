"""Sphinx configuration for PyRemark42 documentation."""

from __future__ import annotations

project = "PyRemark42"
copyright = "2026, PyRemark42 Contributors"
author = "PyRemark42 Contributors"
release = "0.2.0"

extensions = []

templates_path = []
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]

html_theme = "furo"
html_title = "PyRemark42 Documentation"
html_theme_options = {
    "navigation_with_keys": True,
}
