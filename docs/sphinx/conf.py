"""Sphinx configuration for the MomenTUM documentation.

Do not call ``sphinx-build`` by hand. Build with ``python tools/build_docs.py``
(see README, *Building the documentation*), which uses the same strict
settings as CI: any Sphinx warning makes the build fail.

Nothing here needs to change when new code is added. ``autosummary`` finds
every module of ``momentum`` recursively and documents it from its
docstrings, and every Markdown page in ``docs/manuals/`` and ``docs/knowledge/`` is added to the
site automatically. Sources live in ``docs/``; this configuration lives in
``docs/sphinx/`` (``sphinx-build -c docs/sphinx docs ...``), so manuals, notes
and specs stay in their own folders and are still pages of the same site.
"""

from momentum import __version__

# -- Project information -----------------------------------------------------
project = "MomenTUM"
author = "Julian Wörn, Daniel Antala, Francisca Díaz Vaz and Ángel Haro Solís"
copyright = "2026, Julian Wörn, Daniel Antala, Francisca Díaz Vaz and Ángel Haro Solís"
release = __version__
version = ".".join(__version__.split(".")[:2])

# -- General configuration ---------------------------------------------------
extensions = [
    "sphinx.ext.autodoc",  # imports the code and reads its docstrings
    "sphinx.ext.autosummary",  # generates one page per module, recursively
    "sphinx.ext.napoleon",  # understands NumPy-style docstrings
    "sphinx.ext.viewcode",  # adds a "[source]" link to every object
    "sphinx.ext.mathjax",  # renders LaTeX formulas in docstrings and guides
    "myst_parser",  # reads the Markdown pages in docs/
]
source_suffix = {".rst": "restructuredtext", ".md": "markdown"}
templates_path = ["_templates"]  # relative to this folder (docs/sphinx/)
# The site starts at docs/sphinx/index.md. Templates, build output, the blueprint
# (it has its own PDF) and design backups are not pages.
root_doc = "sphinx/index"
exclude_patterns = ["sphinx/_build", "sphinx/_templates", "blueprint", "design"]
language = "en"

# -- autosummary: automatic discovery of modules ----------------------------
autosummary_generate = True
# Only document what each module defines, not what it imports from elsewhere.
autosummary_imported_members = False

# -- autodoc: reading the code -----------------------------------------------
autodoc_member_order = "bysource"
autodoc_typehints = "signature"
# Show default values as written in the code (e.g. ``DEFAULT_WEIGHT``, not 1.5).
autodoc_preserve_defaults = True
# Packages that exist on the laptop but not in CI (licensed tools, course
# frameworks, hardware SDKs): autodoc replaces them with a dummy so that the
# modules importing them can still be documented.
autodoc_mock_imports: list[str] = []

# -- napoleon: NumPy docstring style (see docs/manuals/docstring-guide.md) ----------
napoleon_google_docstring = False
napoleon_numpy_docstring = True
# Private helpers (_name) keep their docstrings in the code, but they are not
# part of the published API reference.
napoleon_include_private_with_doc = False

# -- MyST: Markdown guides -----------------------------------------------------
myst_heading_anchors = 3
myst_enable_extensions = ["dollarmath"]  # $...$ and $$...$$ formulas in the guides

# -- HTML output ---------------------------------------------------------------
html_theme = "furo"
html_title = f"MomenTUM {release}"
html_show_sourcelink = False
html_copy_source = False
