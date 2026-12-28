# formpilot

[![tests](https://github.com/Astitva183/form-autopilot/actions/workflows/tests.yml/badge.svg)](https://github.com/Astitva183/form-autopilot/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/formpilot)](https://pypi.org/project/formpilot/)
[![python](https://img.shields.io/pypi/pyversions/formpilot)](https://pypi.org/project/formpilot/)
![platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)

```bash
uv tool install formpilot      # or: pipx install formpilot
uvx formpilot                  # try it without installing
```

Read any public Google Form from the terminal, see every question it asks, and fill it from:

- **random answers** that follow each question's type, options and validation rules, with optional weights,
- **your own data file** (JSON, CSV, YAML) with placeholders like `{{today}}` and `{{faker:name}}`,
- **an AI chat you already use**: formpilot writes the prompt, you paste it into ChatGPT, Claude or Gemini, and save the reply,
- **any OpenAI-compatible API**: OpenAI, Gemini, Groq, OpenRouter, DeepSeek, or a local Ollama,
- **your saved profile** (name, email, phone…), matched to questions by their titles.

Answers are checked against the form before anything is sent. You can preview with a dry run, or produce pre-filled links that a person reviews and submits.

![formpilot demo: fetch a form, generate answers, dry-run submit, and the wizard](https://raw.githubusercontent.com/Astitva183/form-autopilot/main/docs/demo.gif)

```
formpilot                       # interactive wizard
formpilot fetch URL             # what's in the form?
formpilot submit URL --random --dry-run
```

---

## Install

Works on **Windows, macOS and Linux** with Python 3.9 or newer. It is pure Python and needs no browser or driver, except for forms that need your Google account (see [Forms that need signing in](#forms-that-need-signing-in)).

### One line (recommended)

```bash
uv tool install formpilot
# or
pipx install formpilot
# or, inside a virtual environment
pip install formpilot
```

The same command works in macOS/Linux terminals and in Windows PowerShell. `uv tool` and `pipx` put `formpilot` on your PATH in its own isolated environment.

- **Try it without installing:** `uvx formpilot fetch URL` (or just `uvx formpilot` for the wizard)
- **Upgrade:** `uv tool upgrade formpilot` (or `pipx upgrade formpilot`)
- **A specific version:** `uv tool install formpilot==1.1.0`
- **Clipboard support:** `uv tool install "formpilot[clipboard]"`
- **Forms that need a Google account:** `uv tool install "formpilot[browser]"`
- **Unreleased changes from GitHub:** `uv tool install git+https://github.com/Astitva183/form-autopilot.git`
- **Don't have uv?** macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`. Windows: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`. uv downloads a suitable Python for you if needed.

### From source (to hack on it)

**macOS / Linux**

```bash
git clone https://github.com/Astitva183/form-autopilot.git
cd form-autopilot
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

(A venv is needed on newer Ubuntu/Debian, where plain `pip install` is blocked. Or use `pipx install .` / `uv tool install .`)

**Windows (PowerShell)**

```powershell
git clone https://github.com/Astitva183/form-autopilot.git
cd form-autopilot
py -m venv .venv; .venv\Scripts\Activate.ps1
pip install -e .
```

If PowerShell refuses to run `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once. If the `formpilot` command isn't found, `python -m formpilot` does the same thing.

**Optional: clipboard** (`prompt --copy`): `pip install pyperclip` (or `pip install -e ".[clipboard]"`). On Linux this also needs `xclip`, `xsel` or `wl-clipboard`. Without it, use `-o prompt.md`.

The wizard works in Windows Terminal, PowerShell and cmd. In Git Bash (mintty), arrow-key menus may not work: use Windows Terminal there, or run `winpty formpilot`.

## Quick start

```bash
URL='https://docs.google.com/forms/d/e/<form-id>/viewform'   # the link you share with responders

formpilot fetch "$URL"                                  # 1. see pages, questions, keys, options, rules
formpilot template "$URL" -o answers.csv -n 5           # 2a. fill this in yourself…
formpilot prompt "$URL" -n 30 --persona "first-year students" --copy   # 2b. …or let an AI chat do it
formpilot generate "$URL" -n 30 -o answers.json         # 2c. …or random answers
formpilot validate "$URL" answers.csv                   # 3. check it (auto-fixes small mistakes)
formpilot submit "$URL" --data answers.csv --dry-run    # 4. preview…
formpilot submit "$URL" --data answers.csv --delay 2-6  # …then send
```

Or run `formpilot` with no arguments and the wizard walks through all of it.

**No form handy?** In a clone of this repo, `examples/demo-form.json` is a saved sample form ("Campus Café Feedback", with branching, a grid and a number rule). Every command accepts it in place of a URL, so you can try things offline: `formpilot fetch examples/demo-form.json`, `formpilot submit examples/demo-form.json --random -n 3 --dry-run`. (It isn't a real form, so only dry runs make sense.)

> **On Windows (PowerShell)** the commands are the same, with a few syntax changes: set variables with `$URL = "https://..."`, set env vars with `$env:GROQ_API_KEY = "..."`, and continue long lines with `` ` `` instead of `\`. Quotes inside `--set` work as shown.

## What `fetch` shows

For each page: every question's **key** (used in data files), title, type, whether it's required, its options or answer format, validation rules (number ranges, length, email, URL, regex, checkbox counts), linear-scale labels, and **branching** ("Yes → page 3", "No → submit"). Static text, images and file uploads are listed too.

```bash
formpilot fetch URL --json form.json   # save the schema; any command accepts form.json instead of a URL (works offline)
formpilot fetch URL --md form.md       # Markdown table, handy to paste into an AI chat or docs
```

Every fetch is cached in `./.formpilot/forms/`. When the form has changed since the last fetch (a question added, options edited, a question became required), formpilot says what changed. That matters for scheduled jobs.

## Commands

| command | what it does |
|---|---|
| `fetch FORM` | Show the form's structure. `--json`, `--md` save it. |
| `template FORM -o FILE` | Write a file with one column per question. `-n` sets the row count; `--example` fills the rows with sample answers. |
| `prompt FORM` | Print a prompt for any AI chat. Options: `-n`, `--persona`, `--instructions`, `--copy`, `-o`. |
| `generate FORM` | Write a validated data file. `--mode random` (default) or `--mode ai`. |
| `validate FORM DATA` | Explain every problem row by row. `--fix out.json` writes only the clean, valid rows. Exits 1 when any row is invalid. |
| `submit FORM` | Send responses from `--data FILE`, `--random -n N`, `--profile` or `--set key=value`. |
| `run NAME` | Submit with a saved preset. `preset save / list / show / delete` manage them. |
| `links FORM` | Print pre-filled links, one per response, instead of submitting. |
| `auth login / status / logout` | Your Google account, for forms that need signing in. |
| `profile show / set / unset / match FORM` | Manage saved personal details. |
| `providers` | List the AI providers and whether an API key was found for each. |

`FORM` is a responder link (`…/viewform`, `…/formResponse`, `forms.gle/…`) or a schema file from `fetch --json`.

### `submit` options

| option | |
|---|---|
| `--data FILE` | One response per row (JSON, JSONL, YAML, CSV, TSV). |
| `--random -n N` | N random responses. Options: `--weights`, `--seed`, `--locale en_IN`, `--skip-optional 0.3`. |
| `--profile` | Fill blank answers from your profile. |
| `--fill-random` | Fill blank answers in `--data` rows with random ones. |
| `--set key=value` | The same answer in every row (repeatable). For checkboxes: `--set "place=Cafe; Home"`. |
| `--dry-run` | Validate and preview, send nothing. `--show-body` prints the exact POST body. |
| `--delay 2-6` | Random pause between responses, in seconds (default `1-3`). |
| `--start-row`, `--limit` | Send only part of the file. `--limit 10 --resume` sends the next 10 rows each time you run it. |
| `--resume` | Skip rows a previous run already sent (from the run log). Rows are recognised by content, so you can edit or reorder the file in between. |
| `--browser` | Send with a real browser and your Google account. `--headless` hides the window. |
| `--yes` | Skip the confirmation (for cron). |

Each live run appends to a CSV log in `./.formpilot/runs/` (row, time, status, HTTP code, Google's confirmation message).

A response is only sent again when it certainly didn't arrive. If Google's reply gets lost on the way, the row is marked `unsure`: check the form's responses before sending that one again. The run stops by itself when the form closes or nothing gets through any more.

## Data files

A file holds a list of responses. Column names can be any of:

- the **key** from `fetch` (`full_name`, `rate_us__speed` for a grid row)
- the **question title** (`Full name`), case and punctuation ignored, near misses accepted
- the **entry id** (`entry.2112281434` or `2112281434`)

Columns starting with `_` are notes and are ignored. CSVs saved from Excel load as they are, including Windows "ANSI" encoding and `;`-separated files from European locales.

| question type | value |
|---|---|
| short answer, paragraph | text |
| multiple choice, dropdown, linear scale, rating, grid row | option text (`"new york"` is fixed to `"New York"`, `4.0` to `"4"`) |
| checkboxes, checkbox grid row | JSON list, or `"A; B"` in CSV |
| an "Other" option | any text that isn't one of the options |
| date | `2026-12-17`, `17/12/2026`, plus ` 14:30` if the question asks for a time |
| time / duration | `14:30`, `2:30 pm` / `1:05:00` |

```json
{"responses": [
  {"email": "ann@example.com", "Full name": "Ann Lee", "city": "Paris", "date": "{{today}}", "hobbies": ["Chess", "Running"]},
  {"email": "{{faker:email}}", "Full name": "{{faker:name}}", "city": "{{random}}", "date": "2026-12-01", "hobbies": "Chess; Origami"}
]}
```

See [`examples/`](https://github.com/Astitva183/form-autopilot/tree/main/examples) for JSON, CSV, a weights file, cross-field rules, a daily-report file and a profile.

### Placeholders

Rendered separately for each response:

| placeholder | becomes |
|---|---|
| `{{today}}`, `{{yesterday}}`, `{{tomorrow}}` | `2026-12-17`, or a custom format: `{{today:%d/%m/%Y}}` |
| `{{now}}` | `14:05`, or a custom format: `{{now:%H:%M:%S}}`. `%-H`, `%-d`… drop the leading zero on every OS |
| `{{rand:1-10}}` | a random whole number in the range |
| `{{choice:A\|B\|C}}` | one of the listed values |
| `{{faker:name}}` | any [Faker](https://faker.readthedocs.io/) provider: `email`, `city`, `phone_number`, `company`… |
| `{{profile:email}}` | a value from your profile |
| `{{n}}`, `{{uuid}}` | the response number, a random id |
| `{{random}}` | the whole cell: let the random generator pick a valid answer for this question |

## Random answers

The generator reads each question's title. A "Phone" question gets a phone number, "City" a city, "Age" a plausible age, "College" a college name, "Feedback" a sentence. It respects validation rules: numbers stay in range, text stays within the character limit, email and URL rules get real-looking values, and checkbox counts are obeyed. It follows branching, so each response only answers the pages it would actually reach.

Bias the answers with a weights file:

```yaml
_skip_optional: 0.3          # chance an optional question is left empty
_scales: positive            # all scales/ratings/grids: positive | negative | neutral | extreme | uniform
how_did_you_hear: {Instagram: 5, Friend: 3, Poster: 1}
satisfaction: extreme
languages: {Python: 4, Go: 1, _other: 1}   # _other: sometimes type an "Other" answer
city: [Delhi, Pune, Mumbai]                # text question: pick from a list
age: {min: 18, max: 30}                    # a number, scale point or date in this range
nickname: {_skip: 0.8}                     # or `nickname: skip` to never answer it
```

```bash
formpilot generate URL -n 100 --weights weights.yaml --locale en_IN --seed 42 -o demo.csv
```

### Cross-field rules

Each question is normally answered on its own, so a random "Student" can earn "Over 75k". Add `_rules` to the weights file to keep the answers in a response consistent. A rule looks at answers given earlier in the same response and replaces the weights of questions that come later:

```yaml
_rules:
  - when: {role: Student}                  # this response answered "Student"
    then:
      monthly_income: {No income: 5, Under 25k: 1}
      age: {min: 17, max: 24}
      company: skip                        # leave it empty
  - when: {role: [Employed, Self-employed], age: {min: 40}}   # both must hold
    then:
      monthly_income: [25k-75k, Over 75k]
```

| `when:` value | matches when the earlier answer is… |
|---|---|
| `Student` | Student (for checkboxes: Student is ticked) |
| `[Student, Intern]` | any of these |
| `{not: Student}` | anything else |
| `{min: 18, max: 25}` | a number, scale point or date in the range (either end can be left out) |
| `Other` | a typed "Other" answer |

| `then:` value | answer |
|---|---|
| `{A: 5, B: 1}` | weighted options (or text answers); unlisted options are never picked |
| `[A, B]` | one of these, equally likely |
| `A` | always A |
| `{min: 17, max: 24}` | a number, scale point or date in the range |
| `positive`, `negative`, `neutral`, `extreme` | a scale preset |
| `skip` | leave the question empty (optional questions only) |

All of these `then:` values also work at the top level of the file.

- Name questions by key or title, as everywhere else.
- Rules only look back. The `when:` question must come before the `then:` question in the form, because answers are picked in form order.
- A question that was left empty never matches, not even `{not: ...}`.
- If several matching rules set the same question, the last one wins.
- Rules also apply when random answers fill the blanks in your own data (`--fill-random`), based on the answers you gave.
- Mistakes are reported before anything is generated: an option that doesn't exist, a rule that looks forward, `skip` on a required question.
- Rules shape random answers only. For AI-generated answers, describe the same relationships with `--instructions`.

Try it offline:

```bash
formpilot generate examples/demo-form.json --weights examples/cafe-rules.yaml -n 50 -o cafe.csv
```

## AI-generated answers

### With no API key (copy and paste)

```bash
formpilot prompt URL -n 25 --persona "parents of primary-school kids in Bengaluru" \
  --instructions "Mention commute problems in about a third of the comments." --copy
```

The prompt lists every question with its key, options, rules and branching, and asks for strict JSON. Paste it into any chat, save the reply as `responses.json` (formpilot can read JSON even when it's wrapped in prose or code fences), then:

```bash
formpilot validate URL responses.json --fix clean.json
formpilot submit URL --data clean.json --dry-run
```

### With an API

Any server that speaks the OpenAI `/chat/completions` format works.

```bash
formpilot generate URL --mode ai --provider groq -n 50 --persona "gym members" -o ai.json
formpilot generate URL --mode ai --provider deepseek -n 50 -o ai.json

formpilot generate URL --mode ai --provider ollama --model llama3.1 -n 20          # local, no key
formpilot generate URL --mode ai --base-url http://localhost:1234/v1 --model qwen2.5 # LM Studio, vLLM, ...
```

| provider | base URL | key variable |
|---|---|---|
| `openai` | api.openai.com/v1 | `OPENAI_API_KEY` |
| `gemini` | generativelanguage.googleapis.com/v1beta/openai | `GEMINI_API_KEY` |
| `groq` | api.groq.com/openai/v1 | `GROQ_API_KEY` |
| `openrouter` | openrouter.ai/api/v1 | `OPENROUTER_API_KEY` |
| `deepseek` | api.deepseek.com | `DEEPSEEK_API_KEY` |
| `ollama` | localhost:11434/v1 | none |

For any other server set `FORMPILOT_BASE_URL`, `FORMPILOT_MODEL` and `FORMPILOT_API_KEY`. Provider keys such as `OPENAI_API_KEY` are only sent to that provider.

#### API keys: put them in a `.env` file

formpilot reads `./.env` (the folder you run it from) and `~/.formpilot/.env` (your personal defaults, for every folder) on every run, so you don't have to `export` keys in each new terminal:

```ini
# ~/.formpilot/.env   (on Windows: C:\Users\<you>\.formpilot\.env)
GEMINI_API_KEY=...
DEEPSEEK_API_KEY=...
GROQ_API_KEY=...
FORMPILOT_PROVIDER=deepseek      # optional: default for --provider
FORMPILOT_MODEL=deepseek-flash    # optional: default for --model
```

Variables already set in your shell win over `./.env`, which wins over `~/.formpilot/.env`. `formpilot providers` shows which keys were found. Keep `.env` out of git (it's in this repo's `.gitignore`).

Model defaults are only suggestions and providers retire models often. Pass `--model` or set `FORMPILOT_MODEL`. formpilot asks in batches (`--batch-size`), validates every row, drops invalid rows and repeated texts, and asks again until it has `-n` good responses.

## Your profile

```bash
formpilot profile set name "Asha Rao"
formpilot profile set email asha@example.com
formpilot profile set roll_no EIT21CS042
formpilot profile match URL                    # which questions would be filled?
formpilot submit URL --profile --set "Which workshop?=Robotics"
```

Well-known keys (`name`, `email`, `phone`, `college`, `roll_no`, `city`, `company`, `linkedin`…) match the usual ways of asking ("Your full name", "Mobile number", "Enrollment no."). Any other key matches questions that are mostly about it. Questions about someone else ("Father's name", "Emergency contact number") are left alone. The profile lives in `~/.formpilot/profile.yaml`; `FORMPILOT_PROFILE` points to another file.

## Forms that need signing in

Forms that require a Google account, allow one response per person, record verified email addresses or ask for files can't be answered over plain HTTP. For those, formpilot can use a real browser:

```bash
uv tool install "formpilot[browser]"     # adds Playwright
formpilot auth login                     # once: sign in to Google in the window that opens

formpilot fetch URL --browser            # read the form with your account
formpilot submit URL --data answers.json --browser
```

- It uses your installed Chrome or Edge, with a separate profile in `~/.formpilot/browser`. You sign in by hand in a normal window; formpilot never sees your password. That folder holds a signed-in session, so treat it like a password. `formpilot auth logout` deletes it.
- After `fetch --browser`, the other commands (`template`, `prompt`, `generate`, `validate`) work with the saved copy of the form.
- Before clicking anything, formpilot compares what Google filled in with your answers. If anything differs, it stops without sending.
- **Files:** give a path as the answer, for example `"your_cv": "cv.pdf"`. Google first puts the file into your own Drive and sends the form's owner a copy. If the file picker can't be operated, the window waits until you add the file yourself.
- **Drafts:** Google saves unfinished answers when you're signed in. formpilot replaces a draft that it left behind itself, for example after an interrupted run. If the draft holds other answers, it stops and leaves the draft alone.
- **CAPTCHA:** formpilot doesn't solve them. It waits until you do.
- Responses are sent as *you*. Google still allows only one per account where the form says so.

## Presets

Save a long `submit` line under a short name:

```bash
formpilot preset save daily "FORM_URL" --data daily-report.yaml --set "Status=Done" --delay 2-6
formpilot run daily --dry-run     # check it
formpilot run daily               # send it
formpilot run daily --set "Status=Blocked"   # change an answer for this run only
```

`preset save` takes the same options as `submit` and checks the form and the answers before saving. A preset is a small YAML file in `~/.formpilot/presets/` that you can edit; `FORMPILOT_PRESETS` points to another folder. File paths are stored in full, so a preset works from any folder.

## Recurring reports

`examples/daily-report.yaml` uses `{{today}}`, `{{now}}` and `{{profile:...}}`, so each day's submission gets fresh values. Save it as a preset (above) and let the system start it.

**macOS / Linux (cron)**: `crontab -e`, then:

```bash
0 9 * * 1-5  cd ~/reports && /path/to/formpilot run daily --yes >> report.log 2>&1
```

**Windows (Task Scheduler)**:

```powershell
schtasks /Create /TN "Daily form" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 09:00 `
  /TR "cmd /c cd /d C:\reports && C:\path\to\formpilot.exe run daily --yes >> report.log 2>&1"
```

`which formpilot` (Windows: `where formpilot`) prints the full path to use.

If the form owner edits the form, the next run warns you that it changed, and `validate` explains what no longer fits.

## How it works

A Google Form page embeds its full structure as `FB_PUBLIC_LOAD_DATA_`: every page, question, option, rule and branch. formpilot parses that (`parser.py`) into pages and fields. It walks the branching for each response to work out the pages visited (`pageHistory`), then POSTs the answers to `…/formResponse` the way the browser does (`entry.<id>`, `entry.<id>_year/_month/_day`, `__other_option__`, `emailAddress`, `fbzx`).

```
formpilot/
  fetcher.py    download the form page, detect sign-in / closed forms
  parser.py     FB_PUBLIC_LOAD_DATA_ -> Form / Page / Field (schema.py)
  validator.py  resolve columns, normalise + check values, walk branching
  payload.py    POST body and pre-filled links
  submitter.py  send with delays, retries, log, resume
  browser.py    answer in a real browser, signed in (optional)
  gen/          random_gen.py, ai_prompt.py, ai_api.py
  cli.py, wizard.py, display.py, store.py, profile.py, presets.py, templating.py, data_io.py
```

Run the tests with `pip install -e '.[dev]' && pytest`.

## Limits

- Without `--browser`, only forms that accept **anonymous** responses: no sign-in, no limit of one response, no verified emails, no organisation-only forms and no **file uploads**. formpilot tells you when a form needs [signing in](#forms-that-need-signing-in).
- Google can change the page format at any time. If parsing breaks, open an issue with the form link.

## Use it responsibly

formpilot is meant for testing forms you own or are allowed to test, generating demo or sample data, and automating your own routine submissions. Don't use it to stuff ballots, skew someone else's survey, or spam a form. It deliberately has no proxy rotation, CAPTCHA solving, or quiz-answer features. Keep the default delays and the dry run.

## Credits

Ideas for reading `FB_PUBLIC_LOAD_DATA_`, page history and branching came from [tienthanh214/googleform-autofill-and-submit](https://github.com/tienthanh214/googleform-autofill-and-submit) (MIT). Feature ideas came from looking at other form fillers: weighted answers, CSV bulk rows, profiles and pre-filled links.

## License

MIT
