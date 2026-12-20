API Reference
=============

Import the validator and its public types from ``validate_bibtex``. The
installed command and ``python -m validate_bibtex`` use the same CLI.

.. py:currentmodule:: validate_bibtex

.. autoclass:: BibTeXValidator
   :members: validate_entry, validate_all, generate_report, preview_changes, apply_changes, apply_automatic, save_updated_bib

.. autoclass:: BibEntry

.. autoclass:: LintMessage

.. autoclass:: ValidationResult

.. autofunction:: create_gui_app

.. autofunction:: main
