# Sandbox images

Base images that run untrusted project code inside sandboxes (03 §6, [08](../../docs/AI_FACTORY/08_EXECUTION_ENGINE.md), [12 §5](../../docs/AI_FACTORY/12_DEPLOYMENT_ARCHITECTURE.md)).

Empty in P0. `python312` and `node22` arrive with the Sandbox MVP (P3, E3.7). `php83-composer`, `php74-legacy`, `dotnet8`, `jdk21` and `polyglot` follow in P7 (E7.8). Each image gets its own directory with a `Dockerfile`, is scanned with Trivy in CI, and is pinned by digest in the release manifest.
