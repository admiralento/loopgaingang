JAFWAK372SU datasheet (EE 372B final deliverable), draft Rev 0.1

Compile on Overleaf: zip this folder (or drag it in), New Project > Upload Project.
Main file: main.tex. Compiler: pdfLaTeX. Only packages in TeX Live / Overleaf are used
(helvet, geometry, siunitx, circuitikz, longtable, tabularx, titlesec, fancyhdr, lastpage, caption).
Also builds locally with `latexmk -pdf main.tex` (checked with TeX Live 2025, December 2026): no
errors, 12 pages. Build into another folder (`-output-directory=...`) to keep this one clean.

Contents
  main.tex             the datasheet
  figures/*.pdf, .png  measured-only figures (no simulation), drawn straight into this folder by
                       report/make_figures.py: `uv run poe datasheet-figures` in ldo_bench/. Only the
                       PDFs are used by main.tex; the PNGs are previews.
  figures/chip_*.png,  block diagram, pad map and die photo, copied from the IEEE report folder
  die_image.jpeg       (Bring_Up_of_a_1_2_V_..._Design/figures/), from the EE 372 Milestone 3 report

Where the numbers come from
  - The datasheet quotes measurements, except the Electrical Characteristics table's Sim. column
    (post-layout PEX, tt), which the assignment asks for. No design targets.
  - Sim. and Measured columns of that table: the "Simulation (tt)" and Measured columns of
    ../report/figures/summary.csv (written by `uv run poe report-figures`). Re-copy after
    regenerating. Don't work a number out by hand: add a row to the summary instead.
  - Pin numbers: the chip symbol in LDO_Stable_JAFWAK/ldo_harness.kicad_sch and the die pad map.
    Pin 3 is VMIRROR (per the pad map); the application circuit ties it to VDD.

To regenerate (in ldo_bench/)
  uv run poe report-figures      summary.csv (and the report's sim-vs-measured figures)
  uv run poe datasheet-figures   this folder's figures

Open (marked "TBC" in the PDF)
  1. To confirm: VMIRROR's function, the exposed pad's connection, and the absolute maximum ratings
     (1.9 V and 21 mA are the bench's safety limits, not process ratings).
  2. Possible later measurements (not planned for this draft): PSRR at 20 mA, dropout against load
     current, VDD-pin current enabled / disabled, output noise, phase margin, start-up with other
     C_OUT, PSRR above 200 kHz on a trusted instrument.
