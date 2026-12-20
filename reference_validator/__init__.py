"""Validate and selectively update BibTeX bibliographies."""

__all__ = ["BibEntry", "BibTeXValidator", "LintMessage", "ValidationResult"]


def __getattr__(name):
    # The source scanner and pure matching rules can also be used independently.
    if name in __all__:
        from . import validator

        return getattr(validator, name)
    raise AttributeError(name)
