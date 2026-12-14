#!/usr/bin/env python3
"""Count the transcripts in data/deg_table.tsv that pass an FDR threshold."""
import argparse
import csv
import pathlib

parser = argparse.ArgumentParser()
parser.add_argument("--fdr", type=float, default=0.05)
parser.add_argument("--table", default=str(pathlib.Path(__file__).resolve().parent.parent / "data" / "deg_table.tsv"))
args = parser.parse_args()
with open(args.table, encoding="utf-8") as handle:
    rows = list(csv.DictReader(handle, delimiter="\t"))
passing = [r for r in rows if float(r["FDR"]) < args.fdr]
print(f"{len(passing)} of {len(rows)} transcripts at FDR < {args.fdr}")
