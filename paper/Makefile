# make            tables and PDF
# make check      fail if a generated file is out of date
# make tables IFC_SCHEMAS=/path/to/exp-files   also measure ifc-expwhere again
.PHONY: all tables check clean

all: build/main.pdf

tables:
	python3 scripts/collect_metrics.py
	python3 scripts/render_scoreboard_table.py

check:
	python3 scripts/collect_metrics.py --check
	python3 scripts/render_scoreboard_table.py --check

# Tectonic fetches the packages it needs. Otherwise a TeX Live with llncs is used.
build/main.pdf: main.tex refs.bib tables
	mkdir -p build
	if command -v tectonic >/dev/null; then tectonic --outdir build main.tex; \
	else latexmk -pdf -interaction=nonstopmode -halt-on-error -outdir=build main.tex; fi

clean:
	rm -rf build
