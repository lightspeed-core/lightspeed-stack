# List of source files stored in `src/agent` directory

## [execution/](execution/)

Execute prepared agent requests from native events through projection and
finalize.

## [factory.py](factory.py)

Build pydantic-ai agents from the process-wide :class:`ProviderRegistry`.

## [capabilities/](capabilities/)

Capability factories wired into agents at construction time.

## [types/](types/)

Configuration and error models for agent settings and capabilities.