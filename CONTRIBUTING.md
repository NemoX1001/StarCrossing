# Contributing to StarCrossing

Reports and pull requests are welcome in English or Chinese. Start with a small example that another person can reproduce offline. Keep account details, local history, full JSON results and private paths out of public discussions.

## Reproduce first

Use Linux or WSL, Git and Python 3.11 or later. Work from the root of a trusted checkout in a disposable environment. See [the README](README.md) for an offline preview and an intentional refusal.

```sh
python3 -m unittest discover -s tests -v
python3 -O -m unittest discover -s tests -v
```

A test should never need an authenticated CLI, a model call, a balance query or a paid service. Use temporary directories, local stand-ins and synthetic events. Do not submit recordings or fixtures derived from private conversations.

## Propose a change

1. Describe one user-visible outcome and the failure it addresses. Add a regression test before changing behavior.
2. For routing changes, test explicit choices, refusals and the bundled configuration. Keep targets unconfirmed until an operator reviews them. Do not add silent retries, model changes or permission escalation.
3. For adapter changes, cover success, refusal, incomplete output and failure. Explain which evidence supports a reported model and what happens when it is missing. A model reply cannot establish task acceptance.
4. For changes to commands or output, update both [English](README.md) and [Chinese](README.zh-CN.md) examples, the relevant operator guide and [migration notes](MIGRATION.md). Note any need for renewed configuration review.
5. Report the exact checks run, the interpreter versions and any checks you could not run. Separate simulated behavior from verified external integrations.

For sensitive reports, follow [SECURITY.md](SECURITY.md).
