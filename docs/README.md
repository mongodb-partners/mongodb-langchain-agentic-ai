# Documentation

Reference documentation for `mongodb-langchain-agentic-ai`.

## Start here

- **[Getting Started](getting-started.md)** - install, configure, and run your first turn
- **[Architecture](architecture.md)** - supervisor graph, persistence surfaces, data flow

## Reference

- **[API Reference](api-reference.md)** - HTTP endpoints, CLI commands, Python factories
- **[Configuration](configuration.md)** - every environment variable, collection, and index name

## How-to guides

- **[Developer Guide](developer-guide.md)** - local development loop: lint, type-check, test
- **[Testing](testing.md)** - unit vs. integration tests; required environment
- **[Deployment](deployment.md)** - Dockerfile, docker-compose, Atlas CLI bootstrap
- **[Streaming](streaming.md)** - Kafka → Atlas Stream Processing → change-stream ingestion
- **[Domain Adaptation](domain-adaptation.md)** - swap `domain/` to retarget the reference

## Explanation

- **[Security Model](security.md)** - TLS enforcement, safety wrapper, memory scoping, RBAC

## Operator runbooks

- **[operators/atlas-cli-setup.md](operators/atlas-cli-setup.md)** - one-shot cluster + index provisioning
- **[operators/rbac-example.md](operators/rbac-example.md)** - least-privilege Atlas roles
