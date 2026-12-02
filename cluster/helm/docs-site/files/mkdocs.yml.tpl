site_name: "{{site_name}}"
docs_dir: "{{docs_dir}}"
site_dir: "{{site_dir}}"
use_directory_urls: true
# The one theme every site wears. `name: material` maps to Zensical's built-in
# theme; the builder also appends this block to a repository's own mkdocs.yml
# when that file declares no theme, so the identity has a single home here.
theme:
  name: material
  language: en
  # Absolute paths: a site is served under /<repo>/<ref>/, so the mark and the
  # stylesheet live once at /brand/ instead of once per site. The builder
  # publishes that directory before it builds anything.
  logo: /brand/ashulab-badge-transparent.svg
  favicon: /brand/ashulab-badge.svg
  # No Google Fonts request: the site answers on the intranet and behind a gate,
  # and the system stack reads the same.
  font: false
  features:
    - navigation.tabs
    - navigation.sections
    - navigation.indexes
    - navigation.top
    - toc.follow
    - content.code.copy
    - search.suggest
    - search.highlight
  palette:
    - scheme: slate
      primary: black # the named colour closest to the brand; /brand/ashulab.css sets #0B1220
      accent: cyan # likewise, for #2DD4FF
extra_css:
  - /brand/ashulab.css
markdown_extensions:
  - admonition
  - attr_list
  - def_list
  - tables
  - toc: {permalink: true}
  - pymdownx.superfences:
      custom_fences:
        - name: mermaid
          class: mermaid
          format: !!python/name:pymdownx.superfences.fence_code_format
  - pymdownx.details
  - pymdownx.tabbed:
      alternate_style: true
plugins: [search]
