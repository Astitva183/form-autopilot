# Changelog

## Unreleased

- Random generation is about 3x faster
- AI generation retries rate limits and server errors, and saves the responses it already has if the API fails partway
- Clear one-line errors instead of tracebacks: YAML typos (with the line number), missing or wrong files, a mistyped form path, a bad `--delay`
- Fixed: CSV cells with line breaks lost the break when read back
- `forms.gle` links pasted without `https://` work; `fetch --md` and `links -o` create missing folders

## v1.1.0 — 2026-12-19

First release on PyPI.

**Install from PyPI**
- `uv tool install formpilot`, `pipx install formpilot` or `pip install formpilot`; try it with `uvx formpilot`
- GitHub releases publish to PyPI automatically (Trusted Publishing, no stored token)
- Package metadata: SPDX license, keywords, Python version classifiers, project links; the source archive includes the test fixtures and examples
- README images and links work on the PyPI page

**Answers that agree with each other**
- Cross-field rules in weights files (`_rules` with `when:` / `then:`), so random rows don't contradict themselves: a Student gets a student's income and age, poor service gets poor ratings
- Weights values: a fixed answer (`country: India`), a list of options (`year: [1st year, 2nd year]`), a range (`age: {min: 18, max: 30}`, scale points, dates) and `skip`
- YAML `Yes`/`No` (which YAML reads as true/false) now match Yes/No options in weights files
- New example: `examples/cafe-rules.yaml`

**Other**
- CI uses current GitHub Actions versions

## v1.0.0 — 2026-12-17

First release.

**Understand a form**
- `fetch`: every page, question, key, type, option, required flag, validation rule, scale label and branch, as tables or Markdown; schema saved as JSON for offline use
- Schema cache that reports what changed since the last fetch

**Get answers four ways**
- Random answers that follow types, options, validation rules, checkbox counts and branching; title-aware text through Faker; weights file with per-option weights and scale presets
- Your own JSON / JSONL / YAML / CSV / TSV files: columns by key, title or entry id; fuzzy fixes; `{{today}}`, `{{faker:...}}`, `{{profile:...}}`, `{{random}}` placeholders; Excel CSVs (ANSI encoding, `;` separators)
- Copy-paste AI prompt (no key needed) and a reader for AI replies
- OpenAI-compatible API: OpenAI, Gemini, Groq, OpenRouter, DeepSeek, Ollama or any base URL; batched, validated, de-duplicated
- Saved profile matched to questions by title

**Submit safely**
- Dry run, preview, confirmation, random delay between rows, retries with back-off, run log, resume
- Pre-filled links for a person to review and submit

**Everywhere**
- Interactive wizard (`formpilot` with no arguments)
- API keys from `./.env` and `~/.formpilot/.env`; `formpilot providers` shows which keys were found
- Windows, macOS and Linux; Python 3.9+; CI on Ubuntu and Windows
- One-line install: `uv tool install git+https://github.com/Astitva183/form-autopilot.git`
