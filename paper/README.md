# Formally Verified Industrial BIM Parsing and Conformance Validation at 200 MB/s

[Read the v0.1.0 PDF](https://github.com/LTplus-AG/ifc-rattle/releases/download/v0.1.0/ifc-rattle-paper-v0.1.0.pdf) · [LaTeX source](main.tex) · [Build instructions](Makefile) · [Reproduction guide](artifact/README.md)

The paper follows an IFC file from raw STEP bytes to a conformance report. It describes how deliberately broken programs exposed gaps in the contracts and how the authors checked the repairs.

The title refers to parser throughput. The [recorded measurements](data/metrics.json) separate parsing from schema checks. The paper and [release](https://github.com/LTplus-AG/ifc-rattle/releases/tag/v0.1.0) use different snapshots of the proof controls.
