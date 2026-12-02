.PHONY: install test lint build deploy run dry-run

install:
	pip install -r requirements-dev.txt

test:
	python -m pytest

lint:
	ruff check src tests
	cfn-lint template.yaml

build:
	@test -f src/site.json || (echo "Missing src/site.json - copy src/site.example.json and edit it" && exit 1)
	sam build

deploy: build
	sam deploy

dry-run:
	cd src && python -m sanity_blogger.cli run --dry-run

run:
	cd src && python -m sanity_blogger.cli run
