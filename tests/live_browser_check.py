"""Try browser mode on Google's real pages: python tests/live_browser_check.py

Fills in a public demo form page by page. The final request is stopped inside
the browser and compared with the answers, so no response is ever recorded.
"""
import html
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).parent))
from formpilot import browser  # noqa: E402
from formpilot.gen.random_gen import RandomFiller, random_results  # noqa: E402
from formpilot.parser import parse_form  # noqa: E402

DEMOS = ["https://docs.google.com/forms/d/e/1FAIpQLSdwcwvrOeBG200L0tCSUHc1MLebycACWIi3qw0UBK31GE26Yg/viewform",
         "https://docs.google.com/forms/d/e/1FAIpQLSezUGYpq5iV9fUXymNoGzogcZgAqHuNBY-dOLR6LSDy2yub1g/viewform"]


def main() -> int:
    os.environ.setdefault("FORMPILOT_BROWSER_PROFILE", tempfile.mkdtemp())
    failed = 0
    with browser.session(headless=True) as s:
        for url in DEMOS:
            posts = []

            def stop_the_last_request(route):
                body = route.request.post_data
                if body is None or "continue=1" in body.split("&"):
                    return route.continue_()
                posts.append({k: v for k, v in parse_qs(body).items()})
                return route.fulfill(content_type="text/html", body="stopped by the check")

            s.context.unroute_all()
            s.context.route("**/formResponse*", stop_the_last_request)
            form = parse_form(*(lambda raw, fbzx, final: (raw, final, fbzx))(*s.read(url)))
            for seed in (1, 2):
                posts.clear()
                res = random_results(form, 1, RandomFiller(form, seed=seed, skip_optional=0.2))[0]
                texts = [k for k in res.answers if form.get_field(k).type == browser.QType.PARAGRAPH]
                if seed == 2 and texts:  # too long for the link, so it has to be typed
                    res.answers[texts[0]] = "A long answer, नमस्ते. " * 200
                reply = s.submit(form, res)
                problem = "" if reply.status == "ok" else reply.message
                if not problem:
                    post = posts[0] if len(posts) == 1 else {}
                    history = ",".join(map(str, res.page_history))
                    partial = json.loads(html.unescape(post["partialResponse"][0]))
                    seen = {e[1]: e[2] for e in partial[0] or []}
                    seen.update({int(k[6:]): v for k, v in post.items() if k.startswith("entry.") and k[6:].isdigit()})
                    if post["pageHistory"] != [history]:
                        problem = f"pageHistory {post['pageHistory']} instead of {history}"
                    for key, want in res.answers.items():
                        f = form.get_field(key)
                        got = seen.get(f.entry_id)
                        dated = [k for k in post if k.startswith(f"{f.param}_") and not k.endswith("_sentinel")]
                        if f.type == browser.QType.EMAIL or (got is None and dated):
                            continue
                        if sorted(v.strip() for v in got or []) != sorted(v.strip() for v in (want if isinstance(want, list) else [want])):
                            problem = problem or f"{f.display_title}: {str(got)[:80]} instead of {str(want)[:80]}"
                print(f"{form.title!r} answers {seed}, pages {res.page_history}: {problem or 'ok, everything arrived; not submitted'}")
                failed += bool(problem)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
