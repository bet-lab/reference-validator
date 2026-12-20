
BibTeX Validator
================

.. grid:: 1 1 2 2
    :gutter: 3

    .. grid-item-card:: :octicon:`check-circle;1em;sd-text-success` Validation
        :link: usage
        :link-type: doc

        Lint BibTeX, check cited publications against provider evidence, and compare citekeys with compiled manuscript files.

    .. grid-item-card:: :octicon:`database;1em;sd-text-primary` Enrichment
        :link: sources
        :link-type: doc

        Look up publication metadata and fill eligible missing fields when the cited work is confirmed.

    .. grid-item-card:: :octicon:`browser;1em;sd-text-warning` Interactive GUI
        :link: gui
        :link-type: doc

        Review findings in your browser, queue eligible fills, check the BibTeX diff, and save.

    .. grid-item-card:: :octicon:`code;1em;sd-text-info` Python API
        :link: api
        :link-type: doc

        Integrate validation and enrichment logic directly into your own Python scripts and workflows.

.. toctree::
   :maxdepth: 2
   :caption: Contents:
   :hidden:

   installation
   usage
   sources
   gui
   logic
   api

Features
--------

- **Offline checks** keep bibliography linting and citation checks local.

- **Online checks** collect evidence from eight sources.

  :gui-badge-crossref:`Crossref` :gui-badge-arxiv:`arXiv` :gui-badge-scholar:`Semantic Scholar` :gui-badge-dblp:`DBLP` :gui-badge-pubmed:`PubMed` :gui-badge-zenodo:`Zenodo` :gui-badge-datacite:`DataCite` :gui-badge-openalex:`OpenAlex`
