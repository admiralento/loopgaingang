EE 372B LDO Bring-Up Report (IEEE conference format)

Compile on Overleaf: New Project > Upload Project > select this zip.
Main file: main.tex (IEEEtran class, built into Overleaf). Compiler: pdfLaTeX.
References: refs.bib (BibTeX, IEEEtran style).
Figures: figures/ (schematic and copper layers are vector PDFs exported from KiCad;
chip block diagram, die layout and pad map are from the EE 372 Milestone 3 report).
figures/results/: sim-vs-measured figures copied from ../report/figures/ (drawn by report/make_figures.py,
`uv run poe report-figures` in ldo_bench/). Re-copy them after regenerating. Table IV's numbers are
copied from ../report/figures/summary.csv.
