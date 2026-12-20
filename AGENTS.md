# Maintainer instructions

This repository publishes research notes and tools in English. Keep the AI disclosure visible. Never publish game assets, discs, generated exports or private workspace details.

Start with [RESEARCH.md](RESEARCH.md) for a reproducible experiment, field offsets and open questions. Check the revision and CLI flags before repeating historical tests. Distinguish disc values, executable behavior and GT4R conversion choices. Follow the [licensing and attribution rules](README.md#licensing).

## Private review before publication

Develop, document, validate and commit all new or updated tools and documentation in the private GT4R toolkit first. This includes GitHub Pages content. Present the proposed changes to the project owner and wait for explicit approval of that scope before copying anything into this repository, including branches or pull requests. A private push, passing tests or approval of a previous version does not authorize publication. Transfer only the approved changes. External contributions remain welcome.

Before publishing, run the checks in CONTRIBUTING.md. Prefix every new maintainer commit with `vYYYYMMDD_HHMM` from the local clock at commit time, followed by a space and an English description. For example: `git commit -m "$(date +v%Y%m%d_%H%M) Describe the change"`.
