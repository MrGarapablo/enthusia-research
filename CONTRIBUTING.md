# Contributing

Start with the [research walkthrough and open questions](RESEARCH.md). Submit only work you can share under the [project licenses](README.md#licensing): GPL-3.0-or-later for code and CC BY 4.0 for original documentation. Identify third-party sources and retain their notices.

Maintainers prefix version commits with `vYYYYMMDD_HHMM` using local time, for example `v20261220_1547 Document track draw state`. Contributors can use ordinary descriptive commit titles on their branches.

Pull requests are welcome, including documentation corrections and small reproducible findings. Fork the repository, create a branch, and open a PR against `main`. Use a draft if you want feedback on an interpretation.

1. Describe the observation, what changed, and how someone else can check it. Distinguish measured values from hypotheses and conversion choices. Mention any AI assistance and what you verified independently.
2. For parser or physics changes, include a regression test with **synthetic** input under `tests/`. Never commit game data, disc images, executables, extracted assets, generated packs, or personal paths.
3. After [installing dependencies](README.md#setup), run:

   ```sh
   python -m compileall -q enthusia gt4r
   python -m unittest discover -s tests -v
   ```

4. For changes affecting exported cars, include the disc region, car ID, GT4R version, command and before/after observations. If you cannot run a game test, say which checks are missing. Documentation-only changes can describe how you checked the text or links.

GitHub Actions runs the synthetic suite on pushes and PRs. Passing it does not verify game compatibility. Maintainers review changes before merging; there is no automatic merge. Use [Issues](https://github.com/MrGarapablo/enthusia-research/issues) for bugs and [Discussions](https://github.com/MrGarapablo/enthusia-research/discussions) for open research questions.
