# Changelog

## Unreleased

Browser mode for forms that need a Google account, presets, and a full review of the code.

**Forms that need signing in** (`formpilot[browser]`)
- `submit --browser` answers a form in your Chrome or Edge, signed in as you: forms that require an account, allow one response, record verified emails or ask for files
- `auth login` (sign in once), `auth status`, `auth logout`; `fetch --browser` reads private forms
- Nothing is clicked unless Google shows exactly your answers; CAPTCHAs are left to you
- Drafts that Google saved for your account are never overwritten, unless formpilot left them itself

**Presets**
- `formpilot preset save NAME FORM ...` stores a form with its answers and options; `formpilot run NAME` sends it. `--set` and `-n` can be changed for one run

**Answers are never changed behind your back**
- A different answer is no longer taken for a typo: Tuesday / Thursday, Satisfied / Unsatisfied, 10-30 / 10-20, Ireland / Iceland, O+ / O-. Real typos ("Cofee") are still fixed
- YAML files keep values as typed: `+919876543210`, `010203`, `14:05` and `Yes` used to become other values
- CSV files that start with `sep=;` (written for Excel) are read correctly
- CSV: rows with shifted cells and two columns with the same name are errors; empty Excel rows are ignored; comma-separated checkbox cells (Google Sheets) work; line breaks in cells are kept
- A mistyped placeholder such as `{{today+1}}` is an error instead of being sent as text
- A saved profile no longer answers "Father's name", "Company name" or "Emergency contact number" with your details
- Question titles in any script (Hindi, Japanese, Arabic...) can be used as columns
- `--set` always wins, also when it names a question differently than the data file or preset does (`"Full name=..."` / `full_name`); it used to be ignored then
- A list with only blanks counts as no answer, so a required question is reported; `null` inside a list is no longer sent as the text "None"
- JSON `true` / `false` answer Yes / No questions; nested objects, times like `25:00 pm` and unknown `~user` paths are reported instead of sent or crashing
- `.jsonl` files whose answers contain a line separator (U+2028, common in text pasted from web pages) can be read back
- Checkbox cells keep options made of emoji or symbols: `👍; Yes` used to arrive as `Yes` only

**Your files are safe**
- When the AI returns nothing usable, `generate` reports an error instead of replacing the output file with an empty one
- `validate --fix` refuses to write over the file it checks when that would delete the invalid rows, and never writes an empty file

**Sending**
- A response whose reply got lost is marked `unsure` instead of being sent again, which could create duplicates
- A form that closes or asks for sign-in partway stops the run; those rows used to be counted as sent
- `--limit 10 --resume` sends the next 10 rows; it used to stop after the first 10. `-n 5` with a data file means its first 5 rows; it used to be ignored and every row was sent
- `--resume` recognises rows by content, so an edited or reordered file doesn't skip rows that were never sent
- Ctrl+C is logged and says how to continue; forms whose branches loop forever are reported

**Random answers**
- `Other` works as a fixed answer or in a list, and counts towards "select exactly N"
- Texts for pattern rules like `[A-Z]{2}\d{4}`, grids limited to one answer per column, sensible numbers for "at most 10" and narrow ranges
- Checkbox grids limited to one answer per column get an answer in every row, and texts obey "must not contain" rules
- `generate` lists the questions random answers can't fill

**AI mode**
- Current default models: the old Groq default was shut down in August 2026, and OpenAI, Gemini and DeepSeek replaced theirs
- `--provider` beats the settings in `.env`, and a provider's key is only sent to that provider. **Changed:** a custom `--base-url` now needs `FORMPILOT_API_KEY` or `--api-key`; `OPENAI_API_KEY` is no longer used for it
- Rate limits and server errors are retried, finished batches are kept when the API fails or you press Ctrl+C, and cut-off replies keep their complete rows
- Equal answers to forms without text questions are no longer dropped as duplicates

**Everything else**
- Text in square brackets ("Phone [optional]") is shown and no longer crashes the display
- One-line errors instead of tracebacks; impossible options such as `-n -5` are refused; missing output folders are created
- The wizard survives file errors, asks before replacing a file and refreshes the form
- Editor links are turned into the public link; `forms.gle` links work without `https://`
- `fetch` also reports changed rules, branching and "Other"; `links` accepts `--weights`, `--locale` and `--skip-optional`
- Random generation is about 3x faster, checking data about 40% faster, and preparing responses for forms with hundreds of questions about 3x faster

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
