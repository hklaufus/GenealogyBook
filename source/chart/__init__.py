"""GenealogyChart - an animated map of the places in the start person's ancestor tree.

A second application on top of the same Gramps reading layer that powers the book.
It only ever reads the Gramps database; nothing is written back.

Run from the source/ directory:

    python -m chart --report
    python -m chart --preview 1750,1850

See ../DESIGN_GenealogyChart.md for the design this implements.
"""
