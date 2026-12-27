# List of source files stored in `tests/unit` directory

## [__init__.py](__init__.py)

Unit tests.

## [conftest.py](conftest.py)

Shared pytest fixtures for unit tests.

## [test_configuration.py](test_configuration.py)

Unit tests for functions defined in src/configuration.py.

## [test_configuration_unknown_fields.py](test_configuration_unknown_fields.py)

Test configuration validation for unknown fields.

## [test_inference_provider_derivation.py](test_inference_provider_derivation.py)

Unit tests for deriving ``inference.providers`` from a configuration's OGX providers.

## [test_inference_providers_at_load.py](test_inference_providers_at_load.py)

Unit tests for applying the derived ``inference.providers`` when a configuration is loaded.

## [test_legacy_config_compat.py](test_legacy_config_compat.py)

Unit tests for the in-memory conversion of a legacy two-file configuration.

## [test_lightspeed_stack.py](test_lightspeed_stack.py)

Unit tests for functions defined in src/lightspeed_stack.py.

## [test_log.py](test_log.py)

Unit tests for functions defined in src/log.py.

## [test_ogx_configuration.py](test_ogx_configuration.py)

Unit tests for src/ogx_configuration.py.

## [test_ogx_synthesize.py](test_ogx_synthesize.py)

Unit tests for unified-mode OGX configuration synthesis (LCORE-2336).

