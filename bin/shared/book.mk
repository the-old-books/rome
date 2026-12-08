.DEFAULT_GOAL := help
PYTHON ?= python3
LOGOS := ../bin/logos.py
ALLOW_PARTIAL ?= 0
PRINT_PLAN ?= 0
PUBLISH_EBOOK ?= 1
FLAGS := $(if $(filter 1 true,$(ALLOW_PARTIAL)),--allow-partial,)
PRINT_FLAGS := $(FLAGS) $(if $(filter 1 true,$(PRINT_PLAN)),--plan,)
.PHONY: help fetch import normalize validate status doctor plan pdf cover ebook ebook-release ebook-check publish kdp lulu clean clean-all test suite bw pdf-bw cover-bw ebook-bw ebook-release-bw ebook-check-bw
help:
	@$(PYTHON) $(LOGOS) help $(BOOK)
fetch:
	$(PYTHON) $(LOGOS) fetch $(BOOK)
import:
	$(PYTHON) $(LOGOS) import $(BOOK)
normalize:
	$(PYTHON) $(LOGOS) normalize $(BOOK)
validate:
	$(PYTHON) $(LOGOS) validate $(BOOK)
status:
	$(PYTHON) $(LOGOS) status $(BOOK)
doctor:
	$(PYTHON) $(LOGOS) doctor $(BOOK)
plan:
	$(PYTHON) $(LOGOS) kdp $(BOOK) --plan
pdf cover ebook ebook-release ebook-check suite:
	$(PYTHON) $(LOGOS) $@ $(BOOK) $(FLAGS)
publish:
	$(PYTHON) $(LOGOS) publish $(BOOK) $(if $(filter 1,$(PUBLISH_EBOOK)),,--print-only)
kdp lulu:
	$(PYTHON) $(LOGOS) $@ $(BOOK) $(PRINT_FLAGS)
kdp-% lulu-%:
	$(PYTHON) $(LOGOS) $@ $(BOOK) $(PRINT_FLAGS)
test:
	$(PYTHON) -m unittest discover -s ../bin/tests -v
clean clean-all:
	$(PYTHON) $(LOGOS) $@ $(BOOK)

pdf-bw cover-bw ebook-bw ebook-release-bw ebook-check-bw:
	$(PYTHON) $(LOGOS) $(@:-bw=) $(BOOK) --monochrome $(FLAGS)
bw: pdf-bw
