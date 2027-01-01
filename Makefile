SHELL := /bin/bash
#TODO: We need to rename all those python and config files as well

# Define comma for use in $(if) expressions (where commas are argument separators)
COMMA := ,

ARTIFACT_DIR := $(if $(ARTIFACT_DIR),$(ARTIFACT_DIR),tests/test_results)
PATH_TO_PLANTUML := ~/bin

# Python registry to where the package should be uploaded
PYTHON_REGISTRY = pypi


# Default configuration files (override with: make run CONFIG=myconfig.yaml)
CONFIG ?= lightspeed-stack.yaml
OGX_CONFIG ?= run.yaml

# Container configuration
OGX_CONTAINER_NAME ?= lightspeed-ogx
OGX_IMAGE ?= lightspeed-ogx:local
OGX_PORT ?= 8321
LIGHTSPEED_PROVIDERS_DIR ?= $(shell [ -d providers/lightspeed_stack_providers ] && cd providers && pwd)
CONTAINER_RUNTIME ?= $(shell command -v podman 2>/dev/null || command -v docker 2>/dev/null)

# Doc tools configuration
UML_GENERATOR = uv run pyreverse

.PHONY: run \
	run-ogx \
	build-ogx-image \
	remove-ogx-container \
	stop-ogx-container \
	start-ogx-container \
	wait-for-ogx-health \
	clean-ogx \
	doc \
	docs/models \
	openapi-doc \
	config-doc \
	generate-documentation

run-ogx: ## Run lightspeed-stack directly, without building dependent service/s
	@if [ "$${OTEL_SDK_DISABLED:-true}" = "false" ]; then \
		uv run opentelemetry-instrument python src/lightspeed_stack.py -c $(CONFIG); \
	else \
		uv run python src/lightspeed_stack.py -c $(CONFIG); \
	fi

run: start-ogx-container ## Run the service locally with dependent services
	@echo "Starting Lightspeed Core Stack..."
	@trap 'echo ""; echo "Stopping services..."; $(MAKE) stop-ogx-container' EXIT INT TERM; \
	$(MAKE) run-ogx

build-ogx-image: remove-ogx-container ## Build OGX container image
	@echo "Building OGX container image..."
	@if [ -z "$(CONTAINER_RUNTIME)" ]; then \
		echo "ERROR: No container runtime found. Install podman or docker."; \
		exit 1; \
	fi
	$(CONTAINER_RUNTIME) build -f deploy/ogx/test.containerfile -t $(OGX_IMAGE) .

stop-ogx-container: ## Gracefully stop OGX container
	@if [ -n "$(CONTAINER_RUNTIME)" ] && $(CONTAINER_RUNTIME) inspect $(OGX_CONTAINER_NAME) >/dev/null 2>&1; then \
		echo "Stopping OGX container (timeout: 10s)..."; \
		if $(CONTAINER_RUNTIME) stop -t 10 $(OGX_CONTAINER_NAME) 2>/dev/null; then \
			echo "✓ Container stopped gracefully"; \
		else \
			echo "⚠ Container did not stop gracefully, capturing logs..."; \
			$(CONTAINER_RUNTIME) logs $(OGX_CONTAINER_NAME) > /tmp/ogx-failure.log 2>&1 || true; \
			echo "Logs saved to /tmp/ogx-failure.log"; \
			$(CONTAINER_RUNTIME) kill $(OGX_CONTAINER_NAME) 2>/dev/null || true; \
		fi; \
	fi

remove-ogx-container: ## Remove OGX container (saves logs first)
	@if [ -n "$(CONTAINER_RUNTIME)" ] && $(CONTAINER_RUNTIME) inspect $(OGX_CONTAINER_NAME) >/dev/null 2>&1; then \
		echo "Saving container logs before removal..."; \
		$(CONTAINER_RUNTIME) logs $(OGX_CONTAINER_NAME) > /tmp/ogx-last-run.log 2>&1 || true; \
		echo "Removing OGX container..."; \
		$(CONTAINER_RUNTIME) rm -f $(OGX_CONTAINER_NAME); \
		echo "✓ Container removed (logs saved to /tmp/ogx-last-run.log)"; \
	fi

start-ogx-container: build-ogx-image ## Start OGX container
	@echo "Starting OGX container..."
	$(CONTAINER_RUNTIME) run -d \
		--name $(OGX_CONTAINER_NAME) \
		-p $(OGX_PORT):8321 \
		--health-cmd "curl -f http://localhost:8321/v1/health || exit 1" \
		--health-interval 10s \
		--health-timeout 10s \
		--health-retries 5 \
		--health-start-period 20s \
		-v $(PWD)/$(OGX_CONFIG):/opt/app-root/run.yaml:z \
		-v $(PWD)/$(CONFIG):/opt/app-root/lightspeed-stack.yaml:ro,z \
		-v $(PWD)/scripts/ogx-entrypoint.sh:/opt/app-root/enrich-entrypoint.sh:ro,z \
		-v $(PWD)/src/ogx_configuration.py:/opt/app-root/ogx_configuration.py:ro,z \
		$(if $(LIGHTSPEED_PROVIDERS_DIR),-v $(LIGHTSPEED_PROVIDERS_DIR)/lightspeed_stack_providers:/opt/app-root/providers/lightspeed_stack_providers:ro$(COMMA)z) \
		$(if $(LIGHTSPEED_PROVIDERS_DIR),-v $(LIGHTSPEED_PROVIDERS_DIR)/resources/external_providers:/opt/app-root/src/.llama/providers.d:ro$(COMMA)z) \
		$(if $(LIGHTSPEED_PROVIDERS_DIR),-e EXTERNAL_PROVIDERS_DIR=/opt/app-root/src/.llama/providers.d) \
		-e OPENAI_API_KEY \
		-e BRAVE_SEARCH_API_KEY \
		-e TAVILY_SEARCH_API_KEY \
		-e E2E_OPENAI_MODEL=$${E2E_OPENAI_MODEL:-gpt-5.6-luna} \
		-e TENANT_ID=$${TENANT_ID:-} \
		-e CLIENT_ID=$${CLIENT_ID:-} \
		-e CLIENT_SECRET \
		-e RHAIIS_URL=$${RHAIIS_URL:-} \
		-e RHAIIS_PORT=$${RHAIIS_PORT:-} \
		-e RHAIIS_API_KEY \
		-e RHAIIS_MODEL=$${RHAIIS_MODEL:-} \
		-e RHEL_AI_URL=$${RHEL_AI_URL:-} \
		-e RHEL_AI_PORT=$${RHEL_AI_PORT:-} \
		-e RHEL_AI_API_KEY \
		-e RHEL_AI_MODEL=$${RHEL_AI_MODEL:-} \
		-e GOOGLE_APPLICATION_CREDENTIALS \
		-e VERTEX_AI_PROJECT=$${VERTEX_AI_PROJECT:-} \
		-e VERTEX_AI_LOCATION=$${VERTEX_AI_LOCATION:-} \
		-e WATSONX_BASE_URL=$${WATSONX_BASE_URL:-} \
		-e WATSONX_PROJECT_ID=$${WATSONX_PROJECT_ID:-} \
		-e WATSONX_API_KEY \
		-e LITELLM_DROP_PARAMS=true \
		-e AWS_BEARER_TOKEN_BEDROCK \
		-e OGX_LOGGING=$${OGX_LOGGING:-} \
		-e FAISS_VECTOR_STORE_ID=$${FAISS_VECTOR_STORE_ID:-} \
		-e RH_SERVER_OKP \
		-e SOLR_URL \
		-e SOLR_COLLECTION \
		-e SOLR_VECTOR_FIELD \
		-e SOLR_CONTENT_FIELD \
		-e SOLR_EMBEDDING_MODEL \
		-e SOLR_EMBEDDING_DIM \
		$(OGX_IMAGE)
	@$(MAKE) wait-for-ogx-health

wait-for-ogx-health: ## Wait for OGX container to be healthy
	@echo "Waiting for OGX container to be healthy..."
	@for i in {1..30}; do \
		if curl -sf http://localhost:$(OGX_PORT)/v1/health >/dev/null 2>&1; then \
			echo "✓ OGX is healthy and ready!"; \
			exit 0; \
		fi; \
		echo "  Waiting... (attempt $$i/30)"; \
		sleep 2; \
	done; \
	echo "✗ ERROR: OGX did not become healthy within 60 seconds"; \
	echo "Container logs:"; \
	$(CONTAINER_RUNTIME) logs $(OGX_CONTAINER_NAME); \
	exit 1

clean-ogx: remove-ogx-container ## Remove container and image
	@if [ -n "$(CONTAINER_RUNTIME)" ] && $(CONTAINER_RUNTIME) images -q $(OGX_IMAGE) | grep -q .; then \
		echo "Removing OGX image..."; \
		$(CONTAINER_RUNTIME) rmi $(OGX_IMAGE); \
	fi

run-ogx-local: ## Start OGX with enriched config (for local service mode)
	uv run src/ogx_configuration.py -c $(CONFIG) -i $(OGX_CONFIG) -o $(OGX_CONFIG) && \
	uv run ogx stack run --insecure $(OGX_CONFIG)

test-unit: ## Run the unit tests
	@echo "Running unit tests..."
	@echo "Reports will be written to ${ARTIFACT_DIR}"
	COVERAGE_FILE="${ARTIFACT_DIR}/.coverage.unit" uv run python -m pytest tests/unit --cov=src --cov-report term-missing --cov-report "json:${ARTIFACT_DIR}/coverage_unit.json" --junit-xml="${ARTIFACT_DIR}/junit_unit.xml" --cov-fail-under=60

test-integration: ## Run integration tests tests
	@echo "Running integration tests..."
	@echo "Reports will be written to ${ARTIFACT_DIR}"
	COVERAGE_FILE="${ARTIFACT_DIR}/.coverage.integration" uv run python -m pytest tests/integration --cov=src --cov-report term-missing --cov-report "json:${ARTIFACT_DIR}/coverage_integration.json" --junit-xml="${ARTIFACT_DIR}/junit_integration.xml" --cov-fail-under=10

test-regression: ## Run regression tests for scripts
	@echo "Running regression tests..."
	uv run python -m pytest scripts/ --cov=scripts --cov-report term-missing

test-e2e: ## Run end to end tests for the service
	script -q -e -c "uv run behave --color --format pretty --tags=-skip -D dump_errors=true @tests/e2e/test_list.txt"

test-e2e-local: ## Run end to end tests for the service (no script wrapper)
	uv run behave --color --format pretty --tags=-skip -D dump_errors=true @tests/e2e/test_list.txt

# Tag-based subsets (@cfg_* on features/scenarios). Default runs all config groups; override for one shard, e.g.
#   E2E_BEHAVE_TAG_EXPR='not @skip and @cfg_authorized' make test-e2e-tagged-local
E2E_BEHAVE_TAG_EXPR ?= not @skip and (@cfg_default or @cfg_authorized or @cfg_mcp or @cfg_mcp_invalid or @cfg_mcp_api_auth or @cfg_rbac or @cfg_rh_identity or @cfg_negative or @cfg_skills or @cfg_skills_directory or @cfg_shields or @cfg_byok_pdf or @cfg_compaction or @cfg_a2a or @cfg_lift_and_shift)

test-e2e-tagged: ## Run e2e tests with E2E_BEHAVE_TAG_EXPR (default: all @cfg_*)
	script -q -e -c "uv run behave --color --format pretty --tags=\"$(E2E_BEHAVE_TAG_EXPR)\" -D dump_errors=true @tests/e2e/test_list.txt"

test-e2e-tagged-local: ## Same as test-e2e-tagged without script wrapper
	uv run behave --color --format pretty --tags="$(E2E_BEHAVE_TAG_EXPR)" -D dump_errors=true @tests/e2e/test_list.txt

benchmarks: ## Run benchmarks
	uv run python -m pytest -vv tests/benchmarks/

check-types-src: ## Check type hints in sources only
	uv run mypy -n10 --explicit-package-bases --disallow-untyped-calls --disallow-untyped-defs --disallow-incomplete-defs --ignore-missing-imports --disable-error-code attr-defined src/

check-types-tests: ## Check type hints in tests only
	uv run mypy -n10 --explicit-package-bases --disallow-untyped-calls --disallow-untyped-defs --disallow-incomplete-defs --ignore-missing-imports --disable-error-code attr-defined tests/unit tests/integration tests/e2e/

check-types-scripts: ## Check type hints in scripts only
	uv run mypy -n10 --explicit-package-bases --disallow-untyped-calls --disallow-untyped-defs --disallow-incomplete-defs --ignore-missing-imports --disable-error-code attr-defined scripts

check-types:	check-types-src check-types-tests check-types-scripts ## Checks type hints in sources and tests

security-check: ## Check the project for security issues
	uv run bandit -c pyproject.toml -r src tests

format: ## Format the code into unified format
	uv run black --line-length 88 src tests scripts
	uv run ruff check src tests scripts --fix

schema:	## Generate OpenAPI schema file stored in docs/devel_doc subdirectory
	uv run scripts/generate_openapi_schema.py docs/devel_doc/openapi.json

# Stage the output beside its destination so publishing it is an atomic rename.
define publish-doc
	@set -eu; \
	tmp_dir=$$(mktemp -d "$(dir $(1)).$(notdir $(1)).XXXXXX"); \
	trap 'rm -rf -- "$$tmp_dir"' EXIT; \
	output="$$tmp_dir/$(notdir $(1))"; \
	$(2); \
	mv -f -- "$$output" "$(1)"
endef

openapi-doc:	docs/devel_doc/openapi.json scripts/fix_openapi_doc.py	## Generate OpenAPI documentation
	$(call publish-doc,openapi2.md, \
		uv run openapi-to-markdown --input_file "$<" --output_file "$$tmp_dir/raw.md"; \
		uv run python scripts/fix_openapi_doc.py < "$$tmp_dir/raw.md" > "$$output")

generate-documentation:	devel-doc schema docs/models config-doc	## Generate or regenerated content of the whole /docs subdirectory

doc:	generate-documentation	## Generate or regenerated content of the whole /docs subdirectory

devel-doc:	## Generate documentation for developers
	scripts/gen_doc.py

config-doc:	docs/user_doc/config.html	## Generate the configuration reference (requires jq, pandoc, and xmllint)

docs/user_doc/config.json: src/models/config.py src/constants.py src/utils/dumpers/config_dumper.py \
	src/utils/dumpers/openapi_schema_dumper.py src/utils/json_schema_updater.py uv.lock Makefile
	$(call publish-doc,$@, \
		PYTHONPATH=src uv run python -c 'import sys; from utils.dumpers.config_dumper import dump_schema; dump_schema(sys.argv[1])' "$$tmp_dir/schema.json"; \
		jq . "$$tmp_dir/schema.json" > "$$output")

docs/user_doc/config.md: docs/user_doc/config.json scripts/fix_config_doc.py
	$(call publish-doc,$@, \
		uv run openapi-to-markdown --input_file "$<" --output_file "$$tmp_dir/raw.md"; \
		uv run python scripts/fix_config_doc.py < "$$tmp_dir/raw.md" > "$$output")

docs/user_doc/config.html: docs/user_doc/config.md
	$(call publish-doc,$@, \
		pandoc -s --metadata title=" " --from markdown --to html "$<" -o "$$tmp_dir/raw.html"; \
		xmllint --format "$$tmp_dir/raw.html" > "$$output")

docs/models:	docs/models/requests.puml docs/models/responses.puml docs/models/database.puml docs/models/common.puml docs/models/requests.svg docs/models/responses.svg docs/models/database.svg docs/models/common.svg docs/models/requests.md docs/models/successful_responses.md docs/models/error_responses.md docs/models/common.md docs/models/agents.md docs/models/conversation_summary.md docs/models/common.md	## Generate documentation about models
	rm -f docs/models/packages.puml

docs/models/requests.md:	docs/models/requests.json
	openapi-to-markdown --input_file $< --output_file $@

docs/models/conversation_summary.md:	docs/models/conversation_summary.json
	openapi-to-markdown --input_file $< --output_file $@

docs/models/common.md:	docs/models/common.json
	openapi-to-markdown --input_file $< --output_file $@

docs/models/successful_responses.md:	docs/models/successful_responses.json
	openapi-to-markdown --input_file $< --output_file $@

docs/models/error_responses.md:	docs/models/error_responses.json
	openapi-to-markdown --input_file $< --output_file $@

docs/models/agents.md:	docs/models/agents.json
	openapi-to-markdown --input_file $< --output_file $@

docs/models/requests.json:	$(wildcard src/models/api/requests/*)	## Generate OpenAPI specification with requests models
	uv run src/lightspeed_stack.py --dump-models-group requests
	mv requests.json $@

docs/models/conversation_summary.json:	src/models/compaction.py	## Generate OpenAPI specification with conversation_summary models
	uv run src/lightspeed_stack.py --dump-models-group conversation_summary
	mv conversation_summary.json $@

docs/models/successful_responses.json:	$(wildcard src/models/api/responses/successful/*)	## Generate OpenAPI specification with successful_responses models
	uv run src/lightspeed_stack.py --dump-models-group successful_responses
	mv successful_responses.json $@

docs/models/error_responses.json:	$(wildcard src/models/api/responses/error/*)	## Generate OpenAPI specification with error_responses models
	uv run src/lightspeed_stack.py --dump-models-group error_responses
	mv error_responses.json $@

docs/models/common.json:	$(wildcard src/models/common/*)	## Generate OpenAPI specification with common models
	uv run src/lightspeed_stack.py --dump-models-group common
	mv common.json $@

docs/models/agents.json:	$(wildcard src/models/common/agents/*)	## Generate OpenAPI specification with agents models
	uv run src/lightspeed_stack.py --dump-models-group agents
	mv agents.json $@

docs/models/common_responses.json:	$(wildcard src/models/common/responses/*)	## Generate OpenAPI specification with common_responses models
	uv run src/lightspeed_stack.py --dump-models-group common_responses
	mv common_responses.json $@

docs/models/requests.puml:	$(wildcard src/models/api/requests/*)	## Generate PlantUML class diagram for requests data models
	${UML_GENERATOR} src/models/api/requests/ --output puml --output-directory=docs/models/
	mv docs/models/classes.puml docs/models/requests.puml

docs/models/responses.puml:	$(wildcard src/models/api/responses/error/* src/models/api/responses/successful/*)	## Generate PlantUML class diagram for responses data models
	${UML_GENERATOR} src/models/api/responses/ --output puml --output-directory=docs/models/
	mv docs/models/classes.puml docs/models/responses.puml

docs/models/common.puml:	$(wildcard src/models/common/* src/models/common/agents/* src/models/common/responses/* )	## Generate PlantUML class diagram for common data models
	${UML_GENERATOR} src/models/common/ --output puml --output-directory=docs/models/
	mv docs/models/classes.puml docs/models/common.puml

docs/models/database.puml:	$(wildcard src/models/database/*)	## Generate PlantUML class diagram for database data models
	${UML_GENERATOR} src/models/database/ --output puml --output-directory=docs/models/
	mv docs/models/classes.puml docs/models/database.puml

docs/models/requests.svg:	docs/models/requests.puml	## Generate an SVG with requests data models
	pushd docs/models && \
	java -jar ${PATH_TO_PLANTUML}/plantuml.jar requests.puml -tsvg && \
	xmllint --format classes.svg > requests.svg && \
	rm -f classes.svg && \
	popd

docs/models/responses.svg:	docs/models/responses.puml	## Generate an SVG with responses data models
	pushd docs/models && \
	java -jar ${PATH_TO_PLANTUML}/plantuml.jar responses.puml -tsvg && \
	xmllint --format classes.svg > responses.svg && \
	rm -f classes.svg && \
	popd

docs/models/common.svg:	docs/models/common.puml	## Generate an SVG with common data models
	pushd docs/models && \
	java -jar ${PATH_TO_PLANTUML}/plantuml.jar common.puml -tsvg && \
	xmllint --format classes.svg > common.svg && \
	rm -f classes.svg && \
	popd

docs/models/database.svg:	docs/models/database.puml	## Generate a SVG with database data models
	pushd docs/models && \
	java -jar ${PATH_TO_PLANTUML}/plantuml.jar database.puml -tsvg && \
	xmllint --format classes.svg > database.svg && \
	rm -f classes.svg && \
	popd

docs/user_doc/config.puml:	src/models/config.py ## Generate PlantUML class diagram for configuration
	${UML_GENERATOR} $< --output puml --output-directory=docs/user_doc/
	mv docs/user_doc/classes.puml docs/user_doc/config.puml

# Omit --theme rose on the CLI: it fails with some plantuml.jar builds on pyreverse output.
# To use rose, add a line after @startuml: !theme rose  (requires a recent JAR).
# PNG is capped at 4096px per side by default; pyreverse class diagrams are often wider—raise the limit.
docs/user_doc/config.png:	docs/user_doc/config.puml ## Generate an image with configuration graph
	pushd docs/user_doc && \
	java -DPLANTUML_LIMIT_SIZE=16384 -jar ${PATH_TO_PLANTUML}/plantuml.jar config.puml && \
	mv classes.png config.png && \
	popd

docs/user_doc/config.svg:	docs/user_doc/config.puml ## Generate an SVG with configuration graph
	pushd docs/user_doc && \
	java -jar ${PATH_TO_PLANTUML}/plantuml.jar config.puml -tsvg && \
	xmllint --format classes.svg > config.svg && \
	rm -f classes.svg && \
	popd

shellcheck: ## Run shellcheck
	wget -qO- "https://github.com/koalaman/shellcheck/releases/download/stable/shellcheck-stable.linux.x86_64.tar.xz" | tar -xJv \
	shellcheck --version
	shellcheck -- */*.sh

docs-check:	## Run checks against documentation
	markdownlint-cli2 --config pyproject.toml --configPointer /tool/markdownlint-cli2 "**/*.md"

black:	## Check source code using Black code formatter
	uv run black --check --line-length 88 src tests

pylint:	## Check source code using Pylint static code analyser
	uv run pylint src tests

pyright:	## Check source code using Pyright static type checker
	uv run pyright src

docstyle:	## Check the docstring style using Docstyle checker
	uv run pydocstyle -v src

ruff:	## Check source code using Ruff linter
	uv run ruff check src tests scripts --per-file-ignores=tests/*:S101 --per-file-ignores=scripts/*:S101

lint-openapi: ## Lint docs/devel_doc/openapi.json (Spectral OAS ruleset; fail on error)
	@if command -v npx >/dev/null 2>&1; then \
		npx --yes @stoplight/spectral-cli@6 lint docs/devel_doc/openapi.json --fail-severity error --display-only-failures; \
	else \
		echo "lint-openapi: skipping Spectral (npx not found). Install Node.js for OpenAPI lint locally; CI still runs it."; \
	fi

verify:	## Run all linters
	$(MAKE) black
	$(MAKE) pylint
	$(MAKE) pyright
	$(MAKE) ruff
	$(MAKE) docstyle
	$(MAKE) check-types
	$(MAKE) lint-openapi

distribution-archives:	## Generate distribution archives to be uploaded into Python registry
	rm -rf dist
	uv run python -m build

upload-distribution-archives:	## Upload distribution archives into Python registry
	uv run python -m twine upload --repository ${PYTHON_REGISTRY} dist/*

konflux-requirements:	## Generate .konflux/requirements.*.txt files for Konflux hermetic build
	scripts/konflux_resolve.py --profile cpu

# Konflux RPM lock generation. The base image and credentials must be supplied
# on the command line (or environment), e.g.
#   make konflux-rpm-lock KONFLUX_BASE_IMAGE=<image> RHSM_ACTIVATION_KEY=<key> RHSM_ORG_ID=<org>
RHSM_ACTIVATION_KEY ?=
RHSM_ORG_ID ?=
KONFLUX_RPMS_IN ?= .konflux/rpms.in.yaml
KONFLUX_RPMS_LOCK ?= .konflux/rpms.lock.yaml
KONFLUX_BASE_IMAGE ?=

konflux-rpm-lock:	## Generate .konflux/rpms.lock.yaml file for Konflux build (requires KONFLUX_BASE_IMAGE, RHSM_ACTIVATION_KEY and RHSM_ORG_ID)
	@if [ -z "$(KONFLUX_BASE_IMAGE)" ] || [ -z "$(RHSM_ACTIVATION_KEY)" ] || [ -z "$(RHSM_ORG_ID)" ]; then \
		echo "ERROR: set KONFLUX_BASE_IMAGE, RHSM_ACTIVATION_KEY and RHSM_ORG_ID, e.g."; \
		echo "       make konflux-rpm-lock KONFLUX_BASE_IMAGE=<image> RHSM_ACTIVATION_KEY=<key> RHSM_ORG_ID=<org>"; \
		exit 1; \
	fi
	./scripts/generate-rpm-lock.sh \
		-a "$(RHSM_ACTIVATION_KEY)" \
		-g "$(RHSM_ORG_ID)" \
		-i "$(KONFLUX_BASE_IMAGE)" \
		-f "$(KONFLUX_RPMS_IN)" \
		-O rpms.lock.yaml
	mv rpms.lock.yaml $(KONFLUX_RPMS_LOCK)

help: ## Show this help screen
	@echo 'Usage: make <OPTIONS> ... <TARGETS>'
	@echo ''
	@echo 'Available targets are:'
	@echo ''
	@grep -E '^[ a-zA-Z0-9_./-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-33s\033[0m %s\n", $$1, $$2}'
	@echo ''
