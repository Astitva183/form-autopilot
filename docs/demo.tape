# Re-record the README demo:  vhs docs/demo.tape   (run from the repo root, with formpilot installed in .venv)
Output docs/demo.gif

Set Shell "bash"
Set FontSize 14
Set Width 1300
Set Height 860
Set Padding 18
Set Theme "Catppuccin Mocha"
Set TypingSpeed 28ms
Set PlaybackSpeed 1.0

Hide
Type "source .venv/bin/activate && export DEMO=$(mktemp -d) FORMPILOT_HOME=$(mktemp -d) FORMPILOT_PROFILE=/nonexistent && cp examples/demo-form.json $DEMO/ && cd $DEMO && export PS1='$ ' && clear"
Enter
Sleep 1s
Show

# 1. what's in the form?
Type "formpilot fetch demo-form.json"
Sleep 300ms
Enter
Sleep 4.5s

# 2. random answers that follow the form's rules and branching
Type "clear && formpilot generate demo-form.json -n 25 -o answers.csv --seed 7"
Sleep 300ms
Enter
Sleep 1.8s

# 3. preview before sending anything
Type "formpilot submit demo-form.json --data answers.csv --limit 3 --dry-run"
Sleep 300ms
Enter
Sleep 4.5s

# 4. the interactive wizard
Type "clear && formpilot"
Enter
Sleep 1.2s
Type "demo-form.json"
Sleep 400ms
Enter
Sleep 2.5s
Down
Sleep 400ms
Enter
Sleep 800ms
Backspace 2
Sleep 200ms
Type@120ms "5"
Sleep 300ms
Enter
Sleep 700ms
Enter
Sleep 1.5s
Down 8
Sleep 300ms
Enter
Sleep 1.5s
