# lightnovel-get capability plan

This plan makes `lightnovel-get` safe to stop, able to find a novel by its name, and able to get new chapters with one command.
It is for the one owner of the tool, who is the operator of this program.
The program enforces one rule. The same command, typed again, is always the correct next step.
The tool never goes around a bot check, a login page or a locked chapter.
The pull requests in order are PR1, PR2, PR3, PR4, PR5, PR6, PR7, PR8 and PR9.
The reasons for each decision are in `docs/design.html`. Appendix E holds the exact names, rules and signatures. Appendix F lists the tests of today that each PR changes.

## How to read this

One box is one unit of work. Every box names the evidence that checks it. A nested box is a sub-step of the box above it. Check a box only when its evidence exists, a file, a log line, a screenshot, a test run, or a SHA. The body is a how-to. The appendices explain and record.

The program runs `~/.claude/plugins/marketplaces/cursor-plugins/pstack/skills/poteto-mode/playbooks/autopilot-stack.md`. The operator lands the stack. Every PR stops at STACK-READY, and no agent merges a PR.

Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

Four terms have a local meaning in this plan.

- An owner is one fresh Opus 5.5 subagent at high effort that carries one PR in its own git worktree on this Mac.
- A lane is one fresh Opus 5.5 subagent at high effort that checks one scenario in its own git worktree on this Mac. No lane runs on a cloud machine.
- A screenshot is a text capture of a terminal pane, made with `tmux capture-pane -p` and saved as a `.txt` file.
- A video is a recording of a terminal session, made with `script -r` and played with `script -p`.

## Program checklist

### Arm the program

- [ ] State the protocol and this plan to the operator, then stop. Start execution only on the operator's explicit go.
- [ ] The trunk of this program is the branch `novelfull-cli`. The operator chose it on 2026-12-06. Each use of the word trunk in this plan means `origin/novelfull-cli`, and PR1 has `novelfull-cli` as its base. The branch `main` holds the scripts of 2023, so `git show origin/main:src/lightnovel_get/cli.py` fails, and that is correct.
- [ ] Check that trunk holds the package. `git show origin/novelfull-cli:src/lightnovel_get/cli.py` must print the file.
- [ ] Check that trunk holds this plan and the design. Each command must print the file. If one fails, stop and ask the operator to commit and push `docs/`.
  - [ ] `git show origin/novelfull-cli:docs/plan.md`
  - [ ] `git show origin/novelfull-cli:docs/design.html`
- [ ] Read these files at program start. Re-read them at every tick. They are on this Mac under `~/.claude/plugins/marketplaces/cursor-plugins/`, not on trunk.
  - [ ] `pstack/skills/poteto-mode/SKILL.md`
  - [ ] `pstack/skills/poteto-mode/playbooks/autopilot-stack.md`
  - [ ] `pstack/skills/poteto-mode/playbooks/autopilot-full.md`
  - [ ] `pstack/skills/poteto-mode/playbooks/opening-a-pr.md`
  - [ ] `pstack/skills/poteto-mode/playbooks/shipping.md`
  - [ ] `pstack/skills/swarm/SKILL.md`
  - [ ] `cursor-team-kit/skills/control-cli/SKILL.md`
  - [ ] `cursor-team-kit/skills/deslop/SKILL.md`
  - [ ] `pstack/skills/no-comments/SKILL.md`
  - [ ] `pstack/skills/show-me-your-work/SKILL.md`
- [ ] Use the model `claude-opus-5-5` at high effort for every owner, every lane and every audit. The operator set this on 2026-12-04.
- [ ] On the operator's go, arm the audit tick as `/loop 1h` with the tick prompt below. Never leave the cadence to memory.
- [ ] Use this tick prompt, verbatim. "Re-read the execution playbook. Audit the operation against it and fix drift in this tick. Probe every active lane and judge progress by side effects only. Stand down a stuck lane and dispatch its replacement now. Then post a short status message to the operator in chat only when the audit found a tracked change that no earlier status message reported, such as a PR opened, a code-ready head, a round launched or closed, a verdict, a stuck agent and the action taken, a blocker added or cleared, or a decision only the operator can make. Name every such change and nothing else. Do not repeat a table or an unchanged blocker. If the audit found none, end the turn with no reply text. Either way, log this tick's row in your decision trail. The row names the items reported, or none."
- [ ] On the operator's hold or stand-down, send every owner a zero-writes order at once.

### Spawn owners

- [ ] Spawn one owner per PR with the full lifecycle that `autopilot-stack.md` names. Give each owner this plan, the path of `docs/design.html`, and its PR section.
- [ ] Follow this dependency graph. Base each PR on its parent branch, because the program stacks.
  - [ ] PR1 is first. It branches from trunk.
  - [ ] PR2 and PR3 are independent of each other. Both branch from PR1. Two owners can build them at the same time. Both edit `src/lightnovel_get/cli.py` and `tests/test_cli.py` in different parts, so the root chains PR3 onto PR2 when both are clean.
  - [ ] PR4 after PR2 and PR3.
  - [ ] PR5 after PR4. PR6 after PR5.
  - [ ] PR7 after PR4. Its files do not overlap with PR5 and PR6, so a second owner can build it at the same time. The root chains it after PR6.
  - [ ] PR8 after PR6 and PR7. PR9 after PR8.
- [ ] Hold the file boundaries.
  - [ ] Each PR touches only the files in its **Files** block.
  - [ ] PR5 adds no call of the store to `src/lightnovel_get/cli.py`. PR7 adds no call of the search to `src/lightnovel_get/cli.py`.
- [ ] Hold the review gate. PR3, PR6, PR8 and PR9 change an interaction. They wait for the operator's review in chat with screenshots and a video before the operator lands them.
- [ ] Hold the limits of the tool. No owner and no lane sends a request to a real site. No owner writes code that passes a bot check, a login page or a locked chapter, and no owner writes code that decodes a chapter body that a site protects.

### PR mechanics, for every PR

- [ ] Resolve the forge once. The forge is `gh`. `command -v origin` and `command -v gt` find nothing on this Mac. Never require `gt`.
- [ ] Open the PR ready, never draft, per `opening-a-pr.md`. Use `gh pr create --base <base-branch>`. A stack child targets its parent branch.
- [ ] Run the lint and the type check once before the PR-facing push. Push with hooks on. From PR1 on, the commands are `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --strict src` and `uv run pytest -q`.
- [ ] Run `/deslop` before each commit and `/no-comments` before review.
- [ ] Write only the change description in each commit message and each PR description. Add no AI attribution line of any kind. The operator is the only author.
- [ ] Write each message to the operator in ASD-STE100 Simplified Technical English.
- [ ] Triage every Bugbot and security-reviewer comment per `pstack/skills/poteto-mode/references/bugbot-triage.md`. This repository has no review bot today. Check this box when the PR has no bot comment.
- [ ] The owner never rebases onto another branch, never retargets, never merges and never closes a PR. Only the root changes the chain, per `autopilot-stack.md` step 2.
- [ ] Update `README.md` in the same PR that changes what the owner of the tool sees.

### Verdict and merge, for every PR

- [ ] A full swarm runs once, at the code-ready head. Another full swarm runs only for new behavior, a redesign, or a large new diff. A rebase, a merge-conflict resolution, or a minor fix gets a single verifier at the new head. Run each full swarm per `pstack/skills/swarm/SKILL.md`, with `environment` set to local. One gates lane. The ten live lanes from the PR's **Verify, live** block. The perf lane from its **Verify, perf** block. Two audit lanes, each with its own focus, that read the diff and the receipts and distrust the PR body. The root audits the receipts in the STACK-READY report before the verdict.
- [ ] Clean only when every lane is `PASS`. Findings go back to the owner, including a defect that a lane filed as a note. A new head gets a fresh verdict, except for results that stay valid under the patch-id rule in `shipping.md`.
- [ ] The root appends each clean PR to the stack in dependency order with `gh pr edit <pr> --base <parent-branch>`. The operator lands the stack bottom-up per `shipping.md`. No agent merges.

### Boot recipe, for every live lane

Each live lane runs in its own git worktree on this Mac, at the PR head. Drive the terminal through `control-cli` with tmux 3.8. No lane sends a request to a real site.

- [ ] `git fetch origin <head-branch> && git worktree add /tmp/swarm-<pr-id>/worker-<n>/tree <head SHA>`.
- [ ] Run `uv sync` in that tree.
- [ ] Give the lane its own library. `export LIGHTNOVEL_GET_HOME=/tmp/swarm-<pr-id>/worker-<n>/home`. The command uses the variable from PR6 on.
- [ ] Start the local site. `uv run python tests/fixture_site.py --port 0 --chapters <count> --log /tmp/swarm-<pr-id>/worker-<n>/requests.jsonl`. Wait for the line `listening on http://127.0.0.1:<port>`. The default count is 120. Each lane adds the fault flags that its scenario names.
- [ ] Start the command in tmux through the launcher. `tmux new-session -d -s lane<n> -x 120 -y 40 -- uv run python tests/live_cli.py --site http://127.0.0.1:<port> -- <arguments>`. In a lane, "run" and "type" mean this launcher with the given arguments. The novel is the address `http://127.0.0.1:<port>/the-lantern-archivist.html` unless the lane gives a name.
- [ ] Deliver input only with `tmux send-keys`. Read the screen only with `tmux capture-pane -p`. The read-only diagnostics are the request log, `sqlite3 "$LIGHTNOVEL_GET_HOME/library.sqlite3"`, `unzip -v`, and `epubcheck`.
- [ ] Wait for a text on the screen before the next key. Do not use a fixed sleep.
- [ ] Save every screenshot to `/tmp/swarm-<pr-id>/worker-<n>/<slug>.txt` and return the paths with the report.
- [ ] Kill the tmux session and the local site at the end. Remove the worktree with `git worktree remove`.

## Add a local test site and the checks (PR1)

**Depends on.** None.

**Files.**

- [ ] Edit `tests/support.py`.
- [ ] Edit `tests/conftest.py`.
- [ ] Create `tests/fixture_site.py`.
- [ ] Create `tests/live_cli.py`.
- [ ] Create `tests/test_fixture_site.py`.
- [ ] Create `tests/test_epubcheck.py`.
- [ ] Create `.github/workflows/ci.yml`.
- [ ] Edit `pyproject.toml`.
- [ ] Edit `uv.lock`.
- [ ] Edit `tests/test_cli.py`.
- [ ] Edit `tests/test_fetch.py`.
- [ ] Edit `src/lightnovel_get/epub.py`.

**Build.**

- [ ] Move the request handler of the `serve` fixture from `tests/conftest.py` into a class `FixtureServer` in `tests/support.py`, so that the fixture and the local site use one server.
- [ ] Give `serve` a keyword `robots` with the default `Reply(status=404)`. A request for `/robots.txt` gets that reply and takes no reply from the queue.
- [ ] Add an autouse fixture to `tests/conftest.py` that sets `LIGHTNOVEL_GET_HOME` to a folder under `tmp_path`.
- [ ] Write `tests/fixture_site.py`. It serves the pages of `novelfull_pages.site(count)` by path and query, the bytes of `support.PNG` at `/uploads/thumbs/lantern-archivist.jpg`, and a 404 for `/robots.txt`. It prints `listening on http://127.0.0.1:<port>` and adds one JSON line for each request to the `--log` file, with the keys `n`, `path`, `status` and `t`.
- [ ] Give `tests/fixture_site.py` the flags `--port`, `--chapters`, `--log`, `--latency SECONDS`, `--fail POSITION:STATUS[:TIMES]`, `--challenge POSITION`, `--retry-after POSITION:SECONDS`, `--empty POSITION` and `--no-cover`. `--challenge` answers that chapter and each later request with status 403 and the header `cf-mitigated: challenge`. `--empty` serves the chapter page with an empty content element.
- [ ] Write `tests/live_cli.py`. The call `uv run python tests/live_cli.py --site URL -- ARGUMENTS` runs `lightnovel_get.cli.main(ARGUMENTS, make_sources=...)` with one `NovelfullSource(fetcher, base_url=URL)` and exits with its return value.
- [ ] Write `tests/test_epubcheck.py` with the marker `epubcheck`. It writes a book of 5 chapters with `write_epub`, runs `epubcheck <file> --json <out>`, and asserts 0 fatals and 0 errors. It is skipped when `shutil.which("epubcheck")` is `None`.
- [ ] Add `ruff`, `mypy` and `types-requests` to the `dev` group in `pyproject.toml`. Add `[tool.mypy]` with `strict = true` and `files = ["src"]`. Add the marker `epubcheck` to `[tool.pytest.ini_options]`. Run `uv lock`.
- [ ] Fix the lint finding C408 at `tests/test_cli.py:21` and the type error at `src/lightnovel_get/epub.py:47`.
- [ ] Write `.github/workflows/ci.yml`. One job on `ubuntu-latest` runs `uv sync`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy` and `uv run pytest -q`.

**You see.**

- [ ] `uv run python tests/fixture_site.py --port 0 --chapters 12` prints `listening on http://127.0.0.1:<port>`.
- [ ] `uv run python tests/live_cli.py --site http://127.0.0.1:<port> -- "The Lantern Archivist" -c 1-12 -o /tmp/pr1` prints a line that starts with `Saved` and writes one EPUB.
- [ ] The command of the tool behaves as before. No message changes.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_fixture_site.py` gains `test_fail_flag_answers_with_the_status_for_the_given_times`, `test_challenge_flag_sends_the_header`, `test_retry_after_flag_sends_the_header_one_time`, `test_empty_flag_serves_no_text` and `test_each_request_is_one_line_in_the_log`. Run `uv run pytest tests/test_fixture_site.py -q`.
- [ ] `tests/test_epubcheck.py` gains `test_a_small_book_has_no_epubcheck_error`. Run `uv run pytest -m epubcheck -q`.
- [ ] `tests/test_fetch.py` gains `test_robots_reply_does_not_take_a_reply_from_the_queue`. Run `uv run pytest -q`. The result is 105 tests of today plus the new tests, with 0 failures.
- [ ] `uv run ruff check .`, `uv run ruff format --check .` and `uv run mypy` print no finding.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. Trunk has no local site, so record that. At the head, run the launcher with `"The Lantern Archivist" -c 1-12` against a site of 120 chapters. Save `regress.txt`. Pass when the exit code is 0 and `unzip -Z1` shows 12 chapter files.
- [ ] Lane 2. Run all 120 chapters with `--delay 0`. Save `full.txt`. Pass when the exit code is 0, the EPUB has 120 chapter files, and the request log has 126 lines.
- [ ] Lane 3. Start the site with `--fail 37:503` and run all chapters. Save `fail.txt`. Pass when the screen has `Chapter 37 stopped the run`, the file `The Lantern Archivist (1-36).epub` exists, and the log shows 4 requests for chapter 37.
- [ ] Lane 4. Start the site with `--challenge 5` and run all chapters. Save `challenge.txt`. Pass when the screen has `bot check` and the log shows exactly 1 request for chapter 5.
- [ ] Lane 5. Start the site with `--latency 0.3`, run all chapters, and send Ctrl-C when the bar shows 10 chapters or more. Save `ctrlc.txt`. Pass when the exit code is 130 and one EPUB with a range in its name exists.
- [ ] Lane 6. Run the bare command in tmux, type `The Lantern Archivist`, then press Enter at the Chapters question. Save `ask.txt`. Pass when the screen showed both questions and the exit code is 0.
- [ ] Lane 7. Run with the name and `< /dev/null`. Save `script.txt`. Pass when the screen has no question and the EPUB has 120 chapter files.
- [ ] Lane 8. Run with `-c 100-`. Save `tail.txt`. Pass when the file `The Lantern Archivist (100-120).epub` exists with 21 chapter files.
- [ ] Lane 9. Run `epubcheck` on the EPUB of lane 2. Save `epubcheck.txt`. Pass when the output has `0 fatals / 0 errors`.
- [ ] Lane 10. Start the site with `--retry-after 37:3` and run all chapters with `--delay 0`. Save `retry.txt`. Pass when the exit code is 0 and the log shows 2 requests for chapter 37.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The wall time of one run of 120 chapters with `--delay 0` against the local site, and the median time of one answer of the site from the `t` values of the log.
- [ ] Probe. Run the launcher 3 times at the head. Trunk has no local site, so the lane copies `tests/fixture_site.py`, `tests/live_cli.py` and `tests/support.py` from the head into a trunk worktree and runs the same command 3 times there, interleaved.
- [ ] Baseline. Record the trunk wall time first.
- [ ] Rule. The head wall time is within 10 percent of the trunk wall time, and the median answer time of the site is under 5 ms. A slower site would hide the timing of the later PRs.

**Review gate.** None. PR1 is not review-gated.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Compress the EPUB and make its text safe (PR2)

**Depends on.** PR1.

**Files.**

- [ ] Edit `src/lightnovel_get/model.py`.
- [ ] Edit `src/lightnovel_get/epub.py`.
- [ ] Edit `src/lightnovel_get/cli.py`.
- [ ] Edit `tests/test_epub.py`.
- [ ] Edit `tests/test_cli.py`.
- [ ] Edit `tests/test_epubcheck.py`.
- [ ] Edit `tests/fixture_site.py`.
- [ ] Edit `README.md`.

**Build.**

- [ ] Move `Cover` to `model.py` with the fields `data` and `media_type` and the property `file_name`, per Appendix E4.
- [ ] Add `cover_from_bytes`, `xml_safe`, `BookChapter` and `Book` to `epub.py`, per Appendix E9.
- [ ] Change `write_epub` to `write_epub(book: Book, path: Path) -> None`. Add the class `_DeflatedWriter(ebooklib.epub.EpubWriter)` whose `zipinfo` sets `compress_type = zipfile.ZIP_DEFLATED`, and run it with `process()` and `write()`.
- [ ] Set the cover with `book.set_cover(cover.file_name, cover.data, create_page=False)`. Remove the lines `epub.py:45-47` and the `"cover"` spine entry at `epub.py:74`.
- [ ] Pass each string that goes into the book through `xml_safe`.
- [ ] Write to an open file `.<name>.part`, then call `flush`, `os.fsync` and `os.replace`, then `fsync` the folder.
- [ ] In `cli.py`, build the `Book` from the `Novel` and the chapter list before the call of `write_epub`, and make the cover with `cover_from_bytes`. A cover that `cover_from_bytes` refuses gives the warning of today and a book with no cover.
- [ ] Add the flag `--bad-title POSITION` to `tests/fixture_site.py`. It puts the character U+0001 into the title of that chapter.
- [ ] Update the first paragraph and the section on the EPUB in `README.md`.

**You see.**

- [ ] The book of a run of 120 chapters is smaller than before, and `unzip -v` shows `Defl` for each chapter entry.
- [ ] A chapter title with a control character does not stop the write.
- [ ] The book opens at the title page. The cover image shows in the library view of a reader.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_epub.py` gains `test_each_entry_except_mimetype_is_deflated`, `test_mimetype_is_the_first_entry_and_is_stored`, `test_a_control_character_in_a_title_does_not_stop_the_write`, `test_the_spine_starts_with_title_and_nav_with_and_without_a_cover`, `test_cover_media_type_comes_from_the_bytes` and `test_a_cover_that_is_not_an_image_is_refused`. Run `uv run pytest tests/test_epub.py -q`.
- [ ] Change the tests of today that Appendix F lists for PR2.
- [ ] `tests/test_epubcheck.py` gains `test_a_book_with_no_cover_has_no_epubcheck_error`. Run `uv run pytest -m epubcheck -q`.
- [ ] Run `uv run pytest -q` and `uv run mypy`. Both end with no failure.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. The parent branch stands in for trunk, because the program stacks. Run all 120 chapters with `--delay 0` at the parent and at the head. Save `regress.txt`. Pass when both exit codes are 0, both EPUB files have 120 chapter files, and the head file is smaller.
- [ ] Lane 2. Run `unzip -v` on the head EPUB of lane 1. Save `zip.txt`. Pass when the first entry is `mimetype` with `Stored` and each other entry has `Defl`.
- [ ] Lane 3. Run `epubcheck` on the head EPUB of lane 1. Save `epubcheck-cover.txt`. Pass when the output has `0 fatals / 0 errors`.
- [ ] Lane 4. Start the site with `--no-cover` and run 12 chapters. Run `epubcheck` on the book. Save `epubcheck-nocover.txt`. Pass when the screen has the cover warning and the output has `0 fatals / 0 errors`.
- [ ] Lane 5. Start the site with `--bad-title 7` and run 12 chapters at the parent and at the head. Save `badtitle.txt`. Pass when the parent ends with a traceback and no file, and the head ends with exit code 0 and 12 chapter files.
- [ ] Lane 6. Read `content.opf` of the head EPUB of lane 1 with `unzip -p`. Save `opf.txt`. Pass when the cover item has the media type `image/png`, because the site sends PNG bytes at a `.jpg` address.
- [ ] Lane 7. Read the spine in the same `content.opf`. Save `spine.txt`. Pass when the first two `itemref` entries are the title page and the nav page, and no entry names a cover page.
- [ ] Lane 8. Run 12 chapters with `-o` set to a folder that is not writable. Save `readonly.txt`. Pass when the screen has `was not written` and the exit code is 1.
- [ ] Lane 9. Run 12 chapters two times to the same path in tmux and answer `y` to the overwrite question. Save `overwrite.txt`. Pass when the second run asked the question and `unzip -t` reports no error for the file.
- [ ] Lane 10. Run a site of 2000 chapters with `--delay 0`. Save `large.txt`. Pass when the exit code is 0 and no file that ends in `.part` stays in the folder.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The size of the EPUB and the wall time of the run, for a site of 2000 chapters with `--delay 0`.
- [ ] Probe. Run the launcher at the parent and at the head, 3 times each, interleaved. Read the size with `stat -f %z`.
- [ ] Baseline. Record the parent size and the parent time first.
- [ ] Rule. The head size is at most 60 percent of the parent size. The head wall time is at most the parent wall time plus 5 seconds.

**Review gate.** None. PR2 is not review-gated.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Fetch with an interval, robots.txt and a clear stop (PR3)

**Depends on.** PR1.

**Files.**

- [ ] Edit `src/lightnovel_get/fetch.py`.
- [ ] Edit `src/lightnovel_get/cli.py`.
- [ ] Edit `pyproject.toml`.
- [ ] Edit `uv.lock`.
- [ ] Edit `tests/test_fetch.py`.
- [ ] Edit `tests/test_cli.py`.
- [ ] Edit `tests/fixture_site.py`.
- [ ] Edit `README.md`.

**Build.**

- [ ] Add `MIN_DELAY`, `BlockedError`, `LoginWallError`, `RobotsError`, `Retry`, `Waiting`, `classify` and `parse_retry_after` to `fetch.py`, per Appendix E5. Put `BotCheckError` under `BlockedError`. `HostBusyError` and `lock_dir` come in PR6.
- [ ] Change `Fetcher.__init__` to the signature in Appendix E5 without `lock_dir`. The default of `delay` becomes 1.0.
- [ ] Measure the interval from request start to request start with `clock`. For a host that is not `127.0.0.1`, `localhost` or `::1`, use the largest of `delay`, `MIN_DELAY` and the `Crawl-delay`. For a local host, use the larger of `delay` and the `Crawl-delay`.
- [ ] Replace the status branches at `fetch.py:68-77` with one call of `classify`. Raise the error that it returns. For a `Retry`, wait `Retry.wait`, or 1, 2 and 4 seconds, call `on_wait`, and try again up to `retries` times. A wait above `max_wait` raises `FetchError` with the wait in its reason.
- [ ] Before the first request to a host, read `/robots.txt` through the same pacing and give its lines to `RobotFileParser.parse`. Apply the robots.txt rules of Appendix E5.
- [ ] In `cli.py`, set `DEFAULT_DELAY = 1.0` and add the texts of Appendix E12 for a bot check, a login page, a robots.txt rule and a wait to `_explain`.
- [ ] Set `requires-python = ">=3.13.14"` in `pyproject.toml` and run `uv lock`.
- [ ] Add the flags `--challenge-page POSITION`, `--login-wall POSITION`, `--robots FILE` and `--robots-status STATUS` to `tests/fixture_site.py`. `--challenge-page` answers with status 503 and a body that starts with a challenge page, with no `cf-mitigated` header. `--login-wall` answers with a 302 to `/auth/login`.
- [ ] Update the options table and the section on a stop in `README.md`.

**You see.**

- [ ] A run with no `--delay` starts one request each second.
- [ ] A site that asks for a wait gets that wait, and the screen has `asks for a wait of`.
- [ ] A challenge page with no `cf-mitigated` header stops the run after 1 request, with the bot check text.
- [ ] A robots.txt rule that disallows the chapter path stops the run before the first chapter request.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_fetch.py` gains one test for each line of the `classify` order, with the names `test_classify_header_challenge`, `test_classify_challenge_page_with_no_header`, `test_classify_login_redirect`, `test_classify_429_gives_retry_with_the_wait`, `test_classify_503_gives_retry`, `test_classify_other_5xx_gives_retry_with_no_wait`, `test_classify_404`, `test_classify_other_4xx` and `test_classify_200_gives_none`. Run `uv run pytest tests/test_fetch.py -q`.
- [ ] `tests/test_fetch.py` gains `test_interval_runs_from_start_to_start_with_a_fake_clock`, `test_retry_after_seconds_and_http_date`, `test_a_wait_above_max_wait_stops`, `test_delay_below_the_minimum_is_raised_for_a_real_host`, `test_delay_zero_is_kept_for_the_local_host`, `test_robots_disallow_stops_with_no_page_request`, `test_robots_404_permits_each_path`, `test_robots_503_stops`, `test_crawl_delay_raises_the_interval` and `test_the_standard_parser_matches_a_star_in_a_path`.
- [ ] Change the tests of today that Appendix F lists for PR3.
- [ ] Run `uv run pytest -q` and `uv run mypy`. Both end with no failure.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. The parent branch stands in for trunk, because the program stacks. Run all 120 chapters with `--delay 0` at the parent and at the head. Save `regress.txt`. Pass when both EPUB files have 120 chapter files and the head log has exactly 1 line more, for `/robots.txt`.
- [ ] Lane 2. Start the site with `--latency 0.2` and run 12 chapters with no `--delay`. Save `interval.txt`. Pass when the median gap between the `t` values of two chapter requests is between 0.95 and 1.10 seconds.
- [ ] Lane 3. Start the site with `--retry-after 5:3` and run 12 chapters with `--delay 0`. Save `retryafter.txt`. Pass when the screen has `asks for a wait of 3 seconds` and the second request for chapter 5 is 3 seconds or more after the first.
- [ ] Lane 4. Start the site with `--challenge 5` and run 12 chapters. Save `header.txt`. Pass when the screen has `returned a bot check` and the log shows exactly 1 request for chapter 5.
- [ ] Lane 5. Start the site with `--challenge-page 5` and run 12 chapters at the parent and at the head. Save `page.txt`. Pass when the parent log shows 4 requests for chapter 5, and the head log shows exactly 1 with the bot check text on the screen.
- [ ] Lane 6. Start the site with `--login-wall 5` and run 12 chapters. Save `login.txt`. Pass when the screen has `asks for a login` and the log shows no chapter request after chapter 5.
- [ ] Lane 7. Start the site with `--robots` and a file that disallows `/the-lantern-archivist/`. Save `robots.txt`. Pass when the screen has `robots.txt` and the log shows no chapter path.
- [ ] Lane 8. Start the site with `--robots` and a file that has `Crawl-delay` set to 2, and run 6 chapters with `--delay 0`. Save `crawldelay.txt`. Pass when each gap between two chapter requests is 1.9 seconds or more.
- [ ] Lane 9. Start the site with `--robots-status 503` and run 6 chapters. Save `robots503.txt`. Pass when the screen says that the tool stops because of robots.txt, and the log has exactly 1 line.
- [ ] Lane 10. Start the site with `--fail 9:404` and run 12 chapters at the parent and at the head. Save `missing.txt`. Pass when both screens have `does not exist` and both runs stop at chapter 9, because the rule for a missing chapter changes in PR6.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The seconds for each chapter and the request count, for 60 chapters with `--delay 1` and a site latency of 0.3 seconds.
- [ ] Probe. Run the launcher at the parent and at the head, 2 times each, interleaved. Divide the time between the first and the last chapter request by 59.
- [ ] Baseline. Record the parent value first. It is about 1.3 seconds, because the parent waits after each answer.
- [ ] Rule. The head value is between 0.98 and 1.05 seconds. The head sends at most 1 request more than the parent.

**Review gate.** The operator reviews before merge.

- [ ] Copy the screenshots of lanes 3, 5 and 7 into `/tmp/swarm-pr3/review/`.
- [ ] Record a video of 30 to 60 seconds of lane 2 with `script -r /tmp/swarm-pr3/review/pr3-review.rec`.
- [ ] Post the screenshots and the path of the video in chat. Stop at STACK-READY. Wait for the operator.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Give each chapter a key and split the source interface (PR4)

**Depends on.** PR2 and PR3.

**Files.**

- [ ] Edit `src/lightnovel_get/model.py`.
- [ ] Edit `src/lightnovel_get/sources/__init__.py`.
- [ ] Edit `src/lightnovel_get/sources/novelfull.py`.
- [ ] Create `src/lightnovel_get/toc.py`.
- [ ] Edit `src/lightnovel_get/cli.py`.
- [ ] Create `tests/test_toc.py`.
- [ ] Edit `tests/test_novelfull.py`.
- [ ] Edit `tests/test_cli.py`.
- [ ] Edit `tests/test_model.py`.

**Build.**

- [ ] Add `Access`, `Listed`, `Paged`, `Toc` and `toc_total` to `model.py`. Change `ChapterRef` to `key`, `url`, `title` and `access`. Remove `chapter_count` from `Novel` and remove `Chapter`. Appendix E4 has each field.
- [ ] Change the `Source` protocol to `novel`, `chapter` and `clean`, per Appendix E6. Keep `url_for` on the protocol until PR8.
- [ ] In `novelfull.py`, make `novel` return `(Novel, Paged)` from the novel page and the last list page, with `read_page` bound to one list request. The key of a chapter is the path of its address. `Novel.url` is canonical. Remove `ChapterLink`. Split `parse_chapter_content` into `extract_chapter` and `NovelfullSource.clean`.
- [ ] Create `toc.py` with `page_of` and `place`, per Appendix E7.
- [ ] In `cli.py`, keep the loop in memory for this PR. It resolves the selection against `toc_total`, gets the references of the needed pages through `read_page` and `place`, and calls `chapter` and `clean` for each one. Say in the PR description that this loop is temporary and that PR6 deletes it.

**You see.**

- [ ] No message and no file changes.
- [ ] A fresh download of 120 chapters sends 2 list requests fewer than before, because the first and the last list page are not read a second time.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_toc.py` gains `test_page_of_first_and_last_position_of_a_page`, `test_place_numbers_from_one_with_no_gap` and `test_place_keeps_the_first_of_a_repeated_key`. Run `uv run pytest tests/test_toc.py -q`.
- [ ] `tests/test_novelfull.py` gains `test_chapter_key_is_the_address_path`, `test_novel_url_is_canonical` and `test_clean_gives_the_same_text_two_times`.
- [ ] Change the tests of today that Appendix F lists for PR4.
- [ ] Run `uv run pytest -q` and `uv run mypy`. Both end with no failure.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. The parent branch stands in for trunk, because the program stacks. Run all 120 chapters with `--delay 0` at the parent and at the head. Save `regress.txt`. Pass when both EPUB files have the same 120 chapter titles in the same order in the nav page.
- [ ] Lane 2. Compare the two request logs of lane 1. Save `requests.txt`. Pass when the head log has exactly 2 lines fewer than the parent log, and no list page is in the head log two times.
- [ ] Lane 3. Run with `-c 51-60`. Save `page2.txt`. Pass when the log has exactly 1 request with `?page=2` and no other list request after the novel page and the last page.
- [ ] Lane 4. Run with `-c 1-10`. Save `page1.txt`. Pass when the log has no list request after the novel page and the last page.
- [ ] Lane 5. Start the site with `--fail 37:503` and run all chapters. Save `fail.txt`. Pass when the screen has `Chapter 37 stopped the run` and a file with `(1-36)` in its name exists, as at the parent.
- [ ] Lane 6. Start the site with `--challenge 5` and run all chapters. Save `challenge.txt`. Pass when the log shows exactly 1 request for chapter 5.
- [ ] Lane 7. Start the site with `--latency 0.3` and send Ctrl-C after 10 chapters. Save `ctrlc.txt`. Pass when the exit code is 130 and a part file exists, as at the parent.
- [ ] Lane 8. Run the bare command in tmux and answer both questions. Save `ask.txt`. Pass when the run ends with exit code 0.
- [ ] Lane 9. Run with the name `The Lantern Archivist` and `< /dev/null`. Save `name.txt`. Pass when the name still becomes the address with no search, because `url_for` stays until PR8.
- [ ] Lane 10. Run with a name and `--source nowhere`. Save `usage.txt`. Pass when the exit code is 2 and the log is empty.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The request count and the wall time for all 120 chapters with `--delay 0`.
- [ ] Probe. Run at the parent and at the head, 3 times each, interleaved. Count the lines of the log.
- [ ] Baseline. Record the parent count first. It is 127.
- [ ] Rule. The head count is 125. The head wall time is within 10 percent of the parent wall time.

**Review gate.** None. PR4 is not review-gated.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Add the library store (PR5)

**Depends on.** PR4.

**Files.**

- [ ] Create `src/lightnovel_get/store.py`.
- [ ] Edit `src/lightnovel_get/toc.py`.
- [ ] Edit `src/lightnovel_get/model.py`.
- [ ] Create `tests/test_store.py`.
- [ ] Edit `tests/test_toc.py`.
- [ ] Edit `tests/test_model.py`.

**Build.**

- [ ] Add `State` and `on_listed` to `model.py`, per the table in Appendix E4. Add `label` and `is_open` to `ChapterSelection`.
- [ ] Create `store.py` with `default_home`, `NovelRecord`, `StoredChapter`, `TocDiff`, `Shifted` and `Store`, and with the schema of Appendix E8. No code calls the store in this PR.
- [ ] Compress `raw` with `zlib` in `save_body` and expand it in `bodies`.
- [ ] Add `ReadPages`, `ReadAll` and `plan_pages` to `toc.py`, per the rules in Appendix E7.

**You see.**

- [ ] No change. The command does not open the store yet.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_model.py` gains one parametrized test `test_on_listed_follows_the_table` with each row of the table in Appendix E4, and `test_selection_label_and_is_open`.
- [ ] `tests/test_store.py` gains `test_save_body_sets_state_and_text_in_one_transaction`, `test_a_done_row_with_no_text_is_refused_by_the_schema`, `test_sync_toc_complete_keeps_seq_and_moves_positions_after_an_insert`, `test_sync_toc_partial_raises_shifted_and_writes_nothing`, `test_a_locked_chapter_becomes_pending_when_the_list_says_free`, `test_a_done_chapter_stays_done_when_the_list_drops_it`, `test_save_failure_does_not_change_a_done_row`, `test_forget_removes_the_chapters_and_the_aliases`, `test_novel_for_matches_the_title_and_a_remembered_text` and `test_a_failed_cover_is_asked_again_only_for_a_new_address`. Run `uv run pytest tests/test_store.py -q`.
- [ ] `tests/test_store.py` gains `test_a_kill_during_many_writes_leaves_each_done_row_with_its_text`. It starts a child process that calls `save_body` in a loop, sends `SIGKILL`, opens the file again, and reads each row.
- [ ] `tests/test_toc.py` gains `test_plan_for_an_empty_snapshot_reads_the_wanted_pages`, `test_plan_for_new_chapters_at_the_end_reads_no_old_page`, `test_plan_reads_the_old_last_page_when_the_page_count_grew`, `test_plan_is_read_all_when_the_first_page_disagrees`, `test_plan_is_read_all_when_a_stored_position_is_above_the_total` and `test_plan_never_names_page_one_or_the_last_page`. Run `uv run pytest -q` and `uv run mypy`.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. The parent branch stands in for trunk, because the program stacks. Run all 120 chapters with `--delay 0` at the parent and at the head. Save `regress.txt`. Pass when both logs have the same number of lines and both EPUB files have 120 chapter files.
- [ ] Lane 2. Run 12 chapters at the head with `LIGHTNOVEL_GET_HOME` set to an empty folder. Save `nohome.txt`. Pass when the folder is still empty after the run, because no code calls the store yet.
- [ ] Lane 3. Write a script in the lane folder that opens a `Store`, saves 1 novel and 2000 bodies of 25 kB, and prints the time. Save `write2000.txt`. Pass when the script ends and `sqlite3` prints `ok` for `PRAGMA integrity_check`.
- [ ] Lane 4. Start the script of lane 3 in a new home and send `kill -9` after 1 second. Open the file with `sqlite3`. Save `kill.txt`. Pass when `PRAGMA integrity_check` prints `ok`, and the count of rows with the state `done` equals the count of rows where `raw` is not NULL.
- [ ] Lane 5. Run `sqlite3` with an `UPDATE` that sets the state `done` on a row with no `raw`. Save `check.txt`. Pass when SQLite refuses the statement with a CHECK error.
- [ ] Lane 6. Write a script that syncs a list of 120 keys, then a list with one more key before position 40, with `complete=True`. Save `insert.txt`. Pass when each old key keeps its `seq`, the new key has `seq` 121 and position 40, and the key of old position 40 is at position 41.
- [ ] Lane 7. Write a script that calls `sync_toc` with `complete=False` and one key at a wrong position. Save `shifted.txt`. Pass when the call raises `Shifted` and a `SELECT` shows no changed row.
- [ ] Lane 8. Write a script that marks 71 keys as locked in a list of 180, then syncs the list again with 10 of them free. Save `unlock.txt`. Pass when exactly 10 rows moved from `locked` to `pending`.
- [ ] Lane 9. Write a script that calls `forget` for a novel with 120 chapters. Save `forget.txt`. Pass when the tables `chapter` and `alias` have no row for that novel.
- [ ] Lane 10. Open one home from two processes, one that saves bodies and one that calls `novels()` in a loop, for 10 seconds. Save `two.txt`. Pass when no process gets a `database is locked` error.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The median time of one `save_body` call with a body of 25 kB, and the size of the file for 2000 such bodies.
- [ ] Probe. Run the script of lane 3 three times, each time in a new home. Trunk has no store, so this is an absolute budget for the work that the diff adds.
- [ ] Baseline. Record that trunk has no store. Record the time of 2000 writes of the same bytes to plain files with `fsync` as the reference value.
- [ ] Rule. The median `save_body` time is under 20 ms, which is 2 percent of the interval of 1 second. The file is under 60 MB.

**Review gate.** None. PR5 is not review-gated.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Store each chapter when it arrives (PR6)

**Depends on.** PR5.

**Files.**

- [ ] Create `src/lightnovel_get/run.py`.
- [ ] Edit `src/lightnovel_get/epub.py`.
- [ ] Edit `src/lightnovel_get/fetch.py`.
- [ ] Edit `src/lightnovel_get/cli.py`.
- [ ] Create `tests/test_run.py`.
- [ ] Edit `tests/test_cli.py`.
- [ ] Edit `tests/test_epub.py`.
- [ ] Edit `tests/test_fetch.py`.
- [ ] Edit `tests/fixture_site.py`.
- [ ] Edit `tests/live_cli.py`.
- [ ] Edit `README.md`.

**Build.**

- [ ] Create `run.py` with the events, `StopReason`, `Context`, `Opened`, `NovelResult`, `open_novel`, `download` and `exit_code`, per Appendix E10. `update_all` comes in PR9.
- [ ] Add `plan_book`, `book_path`, `fingerprint` and `read_identity` to `epub.py`, per Appendix E9. Chapter file names become `chapter-{seq:05d}.xhtml`.
- [ ] Add `HostBusyError`, the keyword `lock_dir` and the method `close` to `Fetcher`, per Appendix E5.
- [ ] In `cli.py`, open the `Store` in `home` or in `default_home()`, build the `Fetcher` with `lock_dir`, call `open_novel`, show the panel, ask the Chapters question by rule R15, apply rule R8 to the book path, then call `download`.
- [ ] Add `ConsoleSink` to `cli.py` and print the texts of Appendix E12.
- [ ] Apply the rules R1 to R16 of Appendix E2 in `download` and in `cli.py`.
- [ ] Remove `_download`, `_continue_command`, the type `Stop` and the progress part of `_target` from `cli.py`. Remove the temporary loop of PR4.
- [ ] Add the flag `--insert-before POSITION` to `tests/fixture_site.py`. Make `tests/live_cli.py` pass `home` from `LIGHTNOVEL_GET_HOME`.
- [ ] Rewrite the section on a stop in `README.md`, and add a section for the library folder and how to remove it.

**You see.**

- [ ] A stop writes `<Title>.epub` with the chapters that arrived, and the last line tells the owner to type the same command again.
- [ ] The same command after a stop requests no chapter a second time.
- [ ] No file has a progress range in its name, and no command to copy is printed.
- [ ] A run with nothing new prints that the book did not change, and the file keeps its time stamp.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_run.py` gains `test_a_second_run_fetches_only_the_missing_chapters`, `test_a_network_failure_stops_and_keeps_the_stored_chapters`, `test_a_page_with_no_text_is_failed_and_the_run_continues`, `test_five_page_failures_in_a_row_stop_the_run`, `test_failed_chapters_are_tried_after_the_pending_ones_and_do_not_stop_the_run`, `test_a_locked_chapter_is_never_requested`, `test_an_inserted_chapter_gets_its_place_and_old_file_names_stay`, `test_new_chapters_at_the_end_cost_two_list_requests`, `test_a_blocked_error_stops_at_once`, `test_ctrl_c_keeps_the_stored_chapters_and_returns_interrupted`, `test_the_book_is_not_written_again_when_nothing_changed`, `test_a_deleted_book_file_is_written_again` and `test_a_stored_body_that_the_cleaner_refuses_gets_a_note_page`. Each test uses a fake source and a `Store` in `tmp_path`. Run `uv run pytest tests/test_run.py -q`.
- [ ] `tests/test_epub.py` gains `test_a_failed_chapter_between_done_chapters_gets_a_note_page`, `test_a_chapter_that_left_the_site_keeps_its_place_by_seq`, `test_book_path_comes_from_the_selection`, `test_a_long_title_is_cut_so_that_the_part_name_fits`, `test_fingerprint_changes_with_a_new_chapter_and_with_a_new_cover` and `test_read_identity_of_a_book_and_of_a_text_file`.
- [ ] `tests/test_fetch.py` gains `test_a_second_fetcher_on_the_same_host_gets_host_busy` and `test_the_lock_is_free_after_close`.
- [ ] `tests/test_cli.py` gains `test_an_epub_of_the_same_novel_is_replaced_with_no_question`, `test_a_file_that_the_tool_did_not_write_stops_a_run_with_no_terminal` and `test_a_smaller_book_does_not_replace_a_larger_one`. Change the tests of today that Appendix F lists for PR6. Run `uv run pytest -q` and `uv run mypy`.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. The parent branch stands in for trunk, because the program stacks. Run all 120 chapters with `--delay 0` in a new home at the parent and at the head. Save `regress.txt`. Pass when both EPUB files have 120 chapter files and the head home has `library.sqlite3`.
- [ ] Lane 2. Start the site with `--latency 0.05`, run all chapters, and send `kill -9` to the command when the log has 60 chapter lines or more. Run the same command again. Save `kill.txt`. Pass when the EPUB has 120 chapter files, at most 1 chapter path is in the log two times, and no file has a range in its name.
- [ ] Lane 3. Start the site with `--latency 0.1` and send Ctrl-C after 40 chapters. Save `ctrlc.txt`. Pass when the exit code is 130, the screen has `Stopped.` and `type the same command again`, and `The Lantern Archivist.epub` exists.
- [ ] Lane 4. Start the site with `--fail 37:503` and run. Start the site again with no fault and run the same command. Save `network.txt`. Pass when the first run stops at chapter 37 with 36 chapter files, and the second log has only the chapters 37 to 120 as chapter paths.
- [ ] Lane 5. Start the site with `--empty 37` and run all chapters. Save `empty.txt`. Pass when the run reaches chapter 120, the exit code is 1, the screen names chapter 37, and the page of chapter 37 in the book has the note text.
- [ ] Lane 6. Start the site with `--empty` for each position from 37 to 41 and run all chapters. Save `layout.txt`. Pass when the run stops after chapter 41 with the text `page layout`, and the chapters 1 to 36 are in the book.
- [ ] Lane 7. After a full run, start the site again with `--insert-before 40` and run the same command. Save `insert.txt`. Pass when the second log has 3 list requests and exactly 1 chapter request, the book has 121 chapters in the order of the site, and `unzip -Z1` shows each old chapter file name as before.
- [ ] Lane 8. After a full run, start the site again with `--chapters 126` and run the same command. Save `append.txt`. Pass when the second log has at most 9 lines and the book has 126 chapters.
- [ ] Lane 9. Put a text file at the book path. Run in tmux and answer `n`. Run again with `< /dev/null`. Save `foreign.txt`. Pass when the first run asks, both logs show no chapter request, and the second exit code is 2.
- [ ] Lane 10. Start two runs on the same site at the same time, with `--latency 0.2`. Save `busy.txt`. Pass when the second run prints `A second lightnovel-get run uses` and ends with exit code 1, and the first run completes.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The request count of a second run after a stop at chapter 60 of 120, and the seconds for each chapter of a fresh run of 2000 chapters with `--delay 0`.
- [ ] Probe. For the count, start the site with `--fail 61:503`, run, start the site again with no fault, run again, and count the lines of the second log, at the parent and at the head. For the time, run the site of 2000 chapters 2 times at the parent and at the head, interleaved.
- [ ] Baseline. Record the parent values first. At the parent, the second run is the printed command to copy.
- [ ] Rule. The second run at the head sends at most 63 requests, which is 60 chapters, robots.txt and 2 list pages. The head time for each chapter is at most the parent time plus 25 ms.

**Review gate.** The operator reviews before merge.

- [ ] Copy the screenshots of lanes 2, 3, 5 and 9 into `/tmp/swarm-pr6/review/`.
- [ ] Record a video of 30 to 60 seconds of lane 3 with `script -r /tmp/swarm-pr6/review/pr6-review.rec`.
- [ ] Post the screenshots and the path of the video in chat. Stop at STACK-READY. Wait for the operator.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Search a site for a name (PR7)

**Depends on.** PR4.

**Files.**

- [ ] Edit `src/lightnovel_get/sources/__init__.py`.
- [ ] Edit `src/lightnovel_get/sources/novelfull.py`.
- [ ] Create `src/lightnovel_get/lookup.py`.
- [ ] Edit `tests/novelfull_pages.py`.
- [ ] Edit `tests/test_novelfull.py`.
- [ ] Create `tests/test_lookup.py`.
- [ ] Edit `tests/fixture_site.py`.

**Build.**

- [ ] Add `Hit` and `Searchable` to `sources/__init__.py`, per Appendix E6.
- [ ] Add `NovelfullSource.search` and `parse_search` with the selectors of Appendix E6. `search` sends one request to `/search?keyword=` with the query URL-encoded.
- [ ] Create `lookup.py` with the pure functions `norm`, `rank` and `relaxed_queries`, per Appendix E11. `find` comes in PR8.
- [ ] Add `search_page(query)` to `tests/novelfull_pages.py` with three invented novels, "The Lantern Archivist", "Lantern of the Archive" and "Dust and Brass". Serve it at `/search` in `tests/fixture_site.py`, and serve the novel "Dust and Brass" with 12 chapters at `/dust-and-brass.html`.

**You see.**

- [ ] No change. The command does not search yet.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_novelfull.py` gains `test_search_sends_one_request_with_the_encoded_query`, `test_parse_search_reads_title_address_author_and_latest_chapter`, `test_parse_search_of_a_page_with_no_result_is_empty` and `test_novelfull_source_is_searchable`. Run `uv run pytest tests/test_novelfull.py -q`.
- [ ] `tests/test_lookup.py` gains `test_norm_drops_case_punctuation_and_a_leading_article`, `test_rank_puts_the_closest_title_first`, `test_relaxed_queries_gives_at_most_two_words_longest_first` and `test_relaxed_queries_of_one_word_is_empty`. Run `uv run pytest -q` and `uv run mypy`.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. The parent branch stands in for trunk, because the program stacks. Run all 120 chapters with `--delay 0` at the parent and at the head. Save `regress.txt`. Pass when both logs and both chapter counts are equal.
- [ ] Lane 2. Run with the name `The Lantern Archivist` and `< /dev/null` at the head. Save `name.txt`. Pass when the log has no `/search` line, because the lookup by name comes in PR8.
- [ ] Lane 3. Call `NovelfullSource.search("lantern")` against the site from a script in the lane folder. Save `two.txt`. Pass when it prints 2 hits with the two lantern titles and their addresses on the site.
- [ ] Lane 4. Call `search("zzzz")` from the same script. Save `none.txt`. Pass when it prints an empty result and the log has exactly 1 `/search` line.
- [ ] Lane 5. Call `search("dust & brass's")` from the same script. Save `encode.txt`. Pass when the path in the log has the query URL-encoded and the call does not fail.
- [ ] Lane 6. Start the site with `--robots` and a file that disallows `/search`. Call `search("lantern")`. Save `robots.txt`. Pass when the call raises `RobotsError` and the log has no `/search` line.
- [ ] Lane 7. Call `rank("lantern archivst", hits)` on the hits of lane 3. Save `rank.txt`. Pass when the title "The Lantern Archivist" is first.
- [ ] Lane 8. Call `relaxed_queries("lantern archivst")`. Save `relaxed.txt`. Pass when it prints `archivst` and then `lantern`.
- [ ] Lane 9. Read `/dust-and-brass.html` through `NovelfullSource.novel`. Save `second.txt`. Pass when the title is "Dust and Brass" and `toc_total` gives 12.
- [ ] Lane 10. Run `uv run mypy` and `uv run ruff check .` in the lane worktree. Save `checks.txt`. Pass when both print no finding.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The request count of one `search` call, and the time of `parse_search` for a page of 20 results.
- [ ] Probe. A script in the lane folder calls `search` 20 times against the site and counts the log lines. Trunk has no search, so this is an absolute budget for the work that the diff adds.
- [ ] Baseline. Record that trunk has no search.
- [ ] Rule. One call sends exactly 1 request after the robots.txt request. `parse_search` takes under 50 ms for one page.

**Review gate.** None. PR7 is not review-gated.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Find a novel by its name (PR8)

**Depends on.** PR6 and PR7.

**Files.**

- [ ] Edit `src/lightnovel_get/lookup.py`.
- [ ] Edit `src/lightnovel_get/cli.py`.
- [ ] Edit `src/lightnovel_get/sources/__init__.py`.
- [ ] Edit `src/lightnovel_get/sources/novelfull.py`.
- [ ] Edit `tests/test_lookup.py`.
- [ ] Edit `tests/test_cli.py`.
- [ ] Edit `tests/test_novelfull.py`.
- [ ] Edit `README.md`.

**Build.**

- [ ] Add the `Resolution` types and `find` to `lookup.py`, per Appendix E11 and rule R18.
- [ ] In `cli.py`, make `NOVEL` take one word or more and join the words with one space. Call `find`, then `choose` for `Candidates` in a terminal. With no terminal, print the hits and exit with code 2.
- [ ] After the owner picks a hit, call `store.remember` with the typed text.
- [ ] Remove `url_for` from the protocol and from `NovelfullSource`, with `_APOSTROPHES` and `_NOT_SLUG`. Remove `_locate` from `cli.py`.
- [ ] Print the texts of Appendix E12 for no hit and for two hits with no terminal.
- [ ] Rewrite the section on how to download a novel in `README.md`.

**You see.**

- [ ] `lightnovel-get lantern archivst` shows two results and a question, with no quotes on the command line.
- [ ] The same text on the next day asks no novel question and sends no search request.
- [ ] An exact title starts the download with no novel question.
- [ ] An address works as before.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_lookup.py` gains `test_an_address_goes_to_its_source_with_no_search`, `test_a_host_and_path_with_no_scheme_is_an_address`, `test_an_exact_library_title_needs_no_request`, `test_a_remembered_text_finds_its_novel`, `test_a_near_title_goes_to_the_site_search`, `test_one_exact_hit_is_used_with_no_question`, `test_a_library_hit_comes_first_among_the_candidates`, `test_no_hit_tries_the_relaxed_queries_then_gives_not_found` and `test_dashes_in_a_name_become_spaces`. Run `uv run pytest tests/test_lookup.py -q`.
- [ ] `tests/test_cli.py` gains `test_words_with_no_quotes_are_one_name`, `test_two_hits_ask_a_numbered_question` and `test_two_hits_with_no_terminal_return_2_and_list_them`.
- [ ] Change the tests of today that Appendix F lists for PR8. Run `uv run pytest -q` and `uv run mypy`.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. The parent branch stands in for trunk, because the program stacks. Run the address of the novel with `--delay 0` in a new home at the parent and at the head. Save `regress.txt`. Pass when both logs are equal and have no `/search` line.
- [ ] Lane 2. Type `lantern archivst` with no quotes in tmux. Press Enter at the novel question and at the Chapters question. Save `typo.txt`. Pass when the screen lists the two lantern titles and the download of "The Lantern Archivist" starts.
- [ ] Lane 3. Run the same text again on the same home. Save `again.txt`. Pass when the log has no `/search` line and the screen has `(in your library)`.
- [ ] Lane 4. Type `the lantern archivist` in a new home. Save `exact.txt`. Pass when the tool asks no novel question and the log has exactly 1 `/search` line.
- [ ] Lane 5. Run `lantern` with `< /dev/null` in a new home. Save `noterm.txt`. Pass when the screen lists the hits, the exit code is 2, and the log has no chapter path.
- [ ] Lane 6. Type `zzzz qqqq`. Save `nohit.txt`. Pass when the screen has `has no novel that matches`, the exit code is 1, and the log has at most 3 `/search` lines.
- [ ] Lane 7. On a home that has "The Lantern Archivist", type `lantern`. Save `both.txt`. Pass when the question lists the library novel first with `(in your library)` and also lists "Lantern of the Archive".
- [ ] Lane 8. Type `the-lantern-archivist` in a new home. Save `slug.txt`. Pass when the search request has spaces in place of the dashes and the novel is found.
- [ ] Lane 9. Give the address with no scheme, `127.0.0.1:<port>/the-lantern-archivist.html`. Save `host.txt`. Pass when the log has no `/search` line and the download starts.
- [ ] Lane 10. Run with a name and `--source nowhere`. Save `usage.txt`. Pass when the exit code is 2 and the log is empty.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The requests before the first chapter request, for an exact title and for a misspelled title.
- [ ] Probe. Run lanes 4 and 2 in a new home at the head and count the log lines before the first chapter path. At the parent, run the exact title, which uses the address guess.
- [ ] Baseline. Record the parent count first. It is 3, for robots.txt, the novel page and the last list page.
- [ ] Rule. The head count is at most 4 for an exact title and at most 6 for a misspelled title.

**Review gate.** The operator reviews before merge.

- [ ] Copy the screenshots of lanes 2, 5 and 7 into `/tmp/swarm-pr8/review/`.
- [ ] Record a video of 30 to 60 seconds of lane 2 with `script -r /tmp/swarm-pr8/review/pr8-review.rec`.
- [ ] Post the screenshots and the path of the video in chat. Stop at STACK-READY. Wait for the operator.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Add the verbs update, library and forget (PR9)

**Depends on.** PR8.

**Files.**

- [ ] Edit `src/lightnovel_get/cli.py`.
- [ ] Edit `src/lightnovel_get/run.py`.
- [ ] Edit `tests/test_cli.py`.
- [ ] Edit `tests/test_run.py`.
- [ ] Edit `tests/fixture_site.py`.
- [ ] Edit `README.md`.

**Build.**

- [ ] Add `VERBS`, the four command types and `parse_command` to `cli.py`, per Appendix E11 and rule R17. `parse_command` is pure and sends no request.
- [ ] Add `update_all` to `run.py`, per Appendix E10 and the rules R10 and R16.
- [ ] Add the `library` table and the `forget` flow to `cli.py`, with the texts of Appendix E12 and rule R19.
- [ ] After the first complete download of a novel, print the line `To get new chapters later, type: lightnovel-get update`.
- [ ] Add the flag `--challenge-novel` to `tests/fixture_site.py`. It answers each novel page with the bot check of `--challenge`.
- [ ] Rewrite the options part of `README.md` with the verbs, the library folder and the exit codes.

**You see.**

- [ ] `lightnovel-get update` gets the new chapters of each novel in the library and prints one line for each novel.
- [ ] `lightnovel-get library` prints the table and sends no request.
- [ ] `lightnovel-get forget dust and brass` asks, then removes the novel from the library. The book file stays.

**Verify, unit.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] `tests/test_cli.py` gains one parametrized test `test_parse_command`. The line `update` gives `UpdateCommand`, and so does `Update`. The line `update of the heavens` gives `GetCommand` with that name. The line `library` gives `LibraryCommand`, and `library of dust` gives `GetCommand`. The line `get update` gives `GetCommand` with the name `update`. The line `forget dust and brass` gives `ForgetCommand`. The line `forget` with no more words is a usage error.
- [ ] `tests/test_cli.py` gains `test_library_prints_the_table_and_sends_no_request`, `test_forget_asks_in_a_terminal_and_keeps_the_book_file`, `test_forget_with_no_match_prints_the_get_hint_and_returns_2`, `test_forget_by_the_number_of_the_library_table` and `test_update_with_an_empty_library_returns_0`.
- [ ] `tests/test_run.py` gains `test_update_all_runs_each_novel_with_its_remembered_book`, `test_update_skips_a_novel_with_no_open_selection`, `test_update_sends_no_request_to_a_host_after_its_bot_check` and `test_update_returns_1_when_one_novel_was_skipped`. Run `uv run pytest -q` and `uv run mypy`.

**Verify, live.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked. Ten lanes on `claude-opus-5-5` at the PR head, per the boot recipe.

- [ ] Lane 1. Regression lane against trunk. The parent branch stands in for trunk, because the program stacks. Type `lantern archivst` in a new home at the parent and at the head. Save `regress.txt`. Pass when both screens show the same novel question and both runs end with 120 chapter files.
- [ ] Lane 2. Download both novels of the site. Start the site again with `--chapters 126` and run `update`. Save `update.txt`. Pass when the screen has `6 new chapters (121-126)` for the first novel and `no new chapters` for the second, and the only chapter paths in the log are the 6 new ones.
- [ ] Lane 3. With both novels in the library, start the site with `--challenge-novel` and run `update`. Save `blocked.txt`. Pass when the log has no request after the first bot check, the screen reports both novels, and the exit code is 1.
- [ ] Lane 4. Run `library`. Save `library.txt`. Pass when the table has both novels with their stored counts and book paths, and the log is empty.
- [ ] Lane 5. Run `forget dust and brass` in tmux and answer `y`. Then run `library`. Save `forget.txt`. Pass when the novel is not in the table, its EPUB file still exists, and the log is empty.
- [ ] Lane 6. Run `forget me not`. Save `forgetmiss.txt`. Pass when the screen has `lightnovel-get get forget me not`, the exit code is 2, and the log is empty.
- [ ] Lane 7. Run `update of the heavens` with `< /dev/null`. Save `verbname.txt`. Pass when the log has a `/search` line with that text, because more words after `update` make a name.
- [ ] Lane 8. Run `get update` with `< /dev/null`. Save `getverb.txt`. Pass when the log has a `/search` line with the keyword `update`.
- [ ] Lane 9. Run `Update` with a capital letter. Save `case.txt`. Pass when the tool runs the update of the library.
- [ ] Lane 10. Run `update` in a new home. Save `empty.txt`. Pass when the screen has `Your library is empty`, the exit code is 0, and the log is empty.

**Verify, perf.** Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked.

- [ ] Metric. The request count of `update` for 2 novels with nothing new, and the time of the `library` command.
- [ ] Probe. Run `update` 3 times at the head after a full download of both novels, and count the log lines of each run. Time `library` with `time`. Trunk has no verbs, so the lane runs the address of each novel again at the parent as the nearest equal work.
- [ ] Baseline. Record the parent count first. It is the sum of the two runs, each with its own robots.txt request.
- [ ] Rule. One `update` run sends at most 5 requests, which is robots.txt one time and at most 2 list pages for each novel. `library` ends in under 1 second and sends 0 requests.

**Review gate.** The operator reviews before merge.

- [ ] Copy the screenshots of lanes 2, 4 and 5 into `/tmp/swarm-pr9/review/`.
- [ ] Record a video of 30 to 60 seconds of lane 2 with `script -r /tmp/swarm-pr9/review/pr9-review.rec`.
- [ ] Post the screenshots and the path of the video in chat. Stop at STACK-READY. Wait for the operator.

**Merge.**

- [ ] Root's clean verdict at the exact head SHA.
- [ ] Bugbot triage done.
- [ ] The root appends the PR to the stack with its base set to the parent branch, patch-id unchanged.
- [ ] The operator lands it. No agent merges.

## Close the program

- [ ] Every box above is checked with its evidence.
- [ ] Reply to the operator with the report that `autopilot-stack.md` names. Give a link to the root and to the tip of the stack, one verdict line for each PR, and each item that is parked with its reason.

## Appendix A. Prototype evidence

The prototypes ran from a scratch folder on the operator's Mac on 2026-12-04 and 2026-12-05, at commit `5079940`. That folder is not in the repository, so no branch holds them. Each entry gives the method, so that a lane can run it again.

| Question | Method | Result |
|---|---|---|
| Is the EPUB compressed today | Write a book with `lightnovel_get.epub.write_epub`, then run `unzip -v` on the file | Every entry is `Stored`. EbookLib 0.21 builds each entry from `zipfile.ZipInfo(name, date)` at `ebooklib/writer.py:90-91`, and that type defaults to `ZIP_STORED` |
| Patch EbookLib or write an own writer | One book of 2000 chapters of random dictionary words, 53.6 MB of text, written three ways | Today 55.4 MB in 0.50 s. EbookLib with `ZIP_DEFLATED` set in `zipinfo()` 26.4 MB in 2.23 s. A direct `zipfile` writer 26.3 MB in 1.41 s. EPUBCheck 5.4.0 gave 0 errors and 0 warnings for each. The plan takes the patch |
| Is memory a limit | Peak memory of one process that holds the chapters and writes the book | 100 MB for 2000 chapters of 14.6 kB. 201 MB for 5000 chapters. Memory is not a limit |
| Does the standard robots.txt parser match wildcards | `urllib.robotparser.RobotFileParser.parse` on Python 3.13.15 with six paths | Correct for `/*/novel/*/chapter-*`, for `Allow` under `Disallow`, for `*?s=*`, and for `Crawl-delay`. Python 3.13.13 and older have the old matcher |
| What do the checks say today | `uvx ruff check .`, `uvx ruff format --check .`, `mypy --strict src`, `uv run pytest -q` | One lint finding, C408 at `tests/test_cli.py:21`. The format is clean. One type error at `src/lightnovel_get/epub.py:47`. 105 tests pass in 0.51 s |
| Which sites can the tool's own client read | 39 requests through `lightnovel_get.fetch.Fetcher`, one at a time, at most 7 for one host, on 2026-12-04 | Plain requests read novelfull.com, readnovelfull.com, freewebnovel.com, novelfire.net and novelhall.com from start to end. wuxiaworld.com works for free chapters. fenrirealm.com gives the chapter list and no chapter text. Seven hosts gave a bot check, a 503 or a login page |
| How much does a clean step at book time cost | A design agent timed the Novelfull cleaner on stored bodies of 25 kB | 0.83 ms for each chapter, 1.9 s for 2276 chapters. I did not repeat this measurement |
| Which tools does this Mac have for the lanes | `command -v` for each tool | tmux 3.8, epubcheck 5.4.0, gh 2.106.0, sqlite3, unzip and script are present. asciinema is not |

These questions stay unproven.

- The real latency of novelfull.com. The time estimates in the messages use 1 second for each chapter.
- If novelfull.com answers a one-request chapter list today. Other tools use such an address. No request tested it, so the plan keeps the paged list.
- How the reader app of the operator treats a book file that is replaced at the same path. The design keeps the path and the chapter file names stable, which is the rule that helps the readers that were checked.

## Appendix B. Alternatives rejected

| Alternative | Why it lost |
|---|---|
| Scrapy as the fetch layer | It installs 49 packages against 5 for `requests` (measured). At a polite rate the interval sets the speed, so its parallel requests give no gain. It owns the main loop, and the tool must ask questions and stop at the first hard failure. Its pause saves the request queue, and the tool must save the chapters |
| Selenium or Playwright | No measured site needs a browser to render a public page. The one site whose text only a script makes, Fenrir Realm, puts that text behind a check, and a browser must not pass a check |
| A folder of files as the store | Two things must agree, the files and an index. One SQLite transaction holds the state and the body together. All three independent designs chose SQLite |
| The cleaned text in the store | A better cleaner would need a new download of each chapter. The stored site body makes a new clean step free |
| An own EPUB writer now | About 300 lines for no gain that the operator sees today. The plan names the events that make it correct later |
| A `Chain` list form now | No chosen site needs it. It is added with the first site that has no chapter list |
| Flags in place of verbs | `--update`, `--list` and `--forget` work and cannot collide with a novel name. Verbs read better. This is a preference, and the operator can ask for flags before PR9 starts |
| `platformdirs`, Click, cyclopts, questionary | Each one is a dependency for a few lines that the standard library and Rich already give |
| A config file | The library remembers the book path of each novel. A config file gets its place when a second setting needs a home |

## Appendix C. Risks

| Risk | PR | What the owner watches |
|---|---|---|
| The EbookLib patch depends on two internal names, `zipinfo` and the pair `process` and `write` | PR2 | The test that reads the ZIP entry types. It fails at once if a new EbookLib version changes the names |
| A challenge page with no `cf-mitigated` header looks like a normal 503 | PR3 | The classify tests for a 503 with a challenge body and for a 503 with an empty body |
| The first run of a long novel reads every list page before chapter 1 | PR6 | The message that shows the list page count, and the perf rule on requests |
| The move of the stop logic out of `cli.py` changes many tests in one PR | PR6 | The list of tests in Appendix F. No test is deleted without a new test for the same behaviour |
| A site search that returns nothing for a misspelled name | PR8 | The relaxed query rule and the message that tells the operator to give the address |
| A novel whose first word is a verb word | PR9 | The lane that types such a name with and without quotes |
| The control skill for a terminal is a harness, not a product test | all | Each lane names the screen text that it waits for. A lane that uses a fixed sleep is not a pass |
| The branch `main` does not hold the package | Arm | The operator named `novelfull-cli` as the trunk on 2026-12-06. The second box of the checklist proves it |

## Appendix D. Links and reading list

- Read `docs/design.html` before any PR. It gives the reason for each decision in 12 short steps.
- Read Appendix E before you write a signature. A name in Appendix E is a contract between the PRs.
- PR4 and PR6 get `pstack/skills/how/SKILL.md` over `src/lightnovel_get/cli.py` and `src/lightnovel_get/sources/` before the first edit.
- PR5 and PR6 get `pstack/skills/interrogate/SKILL.md` on the store and on the run before the code-ready report, because they hold the lost-work risk.
- Each owner keeps a decision trail per `pstack/skills/show-me-your-work/SKILL.md`, local and not committed.
- The principle skills that this plan applies are `principle-model-the-domain`, `principle-boundary-discipline`, `principle-make-operations-idempotent`, `principle-laziness-protocol`, `principle-subtract-before-you-add`, `principle-migrate-callers-then-delete-legacy-apis`, `principle-sequence-verifiable-units`, `principle-prove-it-works` and `principle-test-behavior-not-implementation`, all under `pstack/skills/`.

## Appendix E. Names, rules and signatures

This appendix is the contract between the pull requests. A name that is marked `today` is in `src/lightnovel_get/` at commit `5079940`. Each other name is new. Three independent designs and three independent reviews produced this version.

### E1. Decisions

| Fork | Decision |
|---|---|
| Store | One SQLite file `library.sqlite3` in the home folder. A chapter row holds the content element as the site gave it, compressed with zlib. The cleaner runs when the book is built |
| Source | `novel(url)` gives the novel and its list. `chapter(ref)` gives one raw chapter. `clean(raw, url)` is pure. `search(query)` is optional. A list is `Listed` or `Paged` |
| Writer | EbookLib 0.21 stays, with a subclass that sets `ZIP_DEFLATED`. A pure `plan_book` makes a `Book` value and `write_epub` writes it |
| Command | Today's form stays. The words `get`, `update`, `library` and `forget` are verbs |
| Dependencies | No new runtime dependency. `requires-python` becomes `>=3.13.14` |

The home folder is `$LIGHTNOVEL_GET_HOME` if it is set. Else it is `~/Library/Application Support/lightnovel-get` on macOS, `$XDG_DATA_HOME/lightnovel-get` if that variable is set, and `~/.local/share/lightnovel-get` in all other cases.

### E2. Rules for what the owner sees

| Id | Rule |
|---|---|
| R1 | The same command, typed again, continues a stopped download and gets new chapters. No command to copy is printed and no part file with the progress in its name is written |
| R2 | The book file name comes from the selection, never from the progress. All chapters give `<Title>.epub`. A part gives `<Title> (<spec>).epub`. A stem is cut so that `.<name>.part` fits in 255 bytes |
| R3 | The book is written after each run that has one stored chapter of the selection or more, also after a stop. Each `Saved` line gives the full path with `~` and the text `N of M chapters` |
| R4 | A book is written when its fingerprint changed or when no file is at its path. A run with nothing new does not write the file again |
| R5 | A `DONE` chapter never leaves a book. A chapter that the site does not list now keeps its place by `seq` |
| R6 | A selected chapter that is `FAILED` or `LOCKED` and has a `DONE` chapter after it gets a short note page at its place, under its own `seq` file name. Chapters after the last `DONE` chapter are absent |
| R7 | Book order is the order of the site list. Chapter file names come from `seq`, which never changes. A chapter that the site inserts gets the next `seq` and its correct place in the order |
| R8 | Before the first chapter request, the tool examines the book path. No file there is fine. An EPUB with the same identifier is replaced only by a book with the same number of chapters or more. For each other file, the tool asks in a terminal with the default No, and with no terminal it stops with exit code 2 before the download |
| R9 | A network failure that stays after the retries stops the run. A chapter page that does not exist or has no text marks that chapter `FAILED` and the run continues. Five such failures in a row of chapters that were `PENDING` stop the run |
| R10 | A bot check, a login page or a robots.txt rule stops the run at once with the name of the host. The tool makes no second try. `update` sends no more requests to that host in the same run |
| R11 | A locked chapter is never requested. The summary gives the count and the range, and a later run gets the chapter when the site frees it |
| R12 | Ctrl-C stops at once. The chapter in flight is not stored, each earlier chapter is, the book is written, and the exit code is 130 |
| R13 | Exit codes. 0 when the run reached its end and no selected chapter is `FAILED`. 1 for a stop or a `FAILED` chapter. 2 for a usage error or a choice that needs a terminal. 130 for Ctrl-C. Locked chapters do not change 0 |
| R14 | The interval runs from request start to request start. The default is 1.0 second. For a host that is not the local machine, the interval is never below 0.5 seconds and never below the `Crawl-delay` of the site |
| R15 | In a terminal, the tool asks which chapters only for a novel that has no stored chapter and when `-c` is absent. A rerun and `update` ask nothing |
| R16 | The library remembers one book for each novel, which is the path and the selection of the last run with an open selection (`all` or `N-`). `update` writes that book only. A part with a closed selection is written by the command that asks for it. A new `-o` moves the remembered path, and the old file stays |
| R17 | A first word is a verb when the words after it fit that verb. `update` and `library` take no words, so with more words the full line is a novel name. `get` and `forget` take the words after them as one name. Verb words ignore case |
| R18 | A name goes first to the library with an exact match only, on the title or on a text that the owner typed before for that novel, after lower case, no punctuation and no leading `the`, `a` or `an`. Each other text goes to the site search. One exact title among the hits is used with no question. Two hits or more give a numbered question in a terminal, and exit code 2 with the list when no terminal is present |
| R19 | `forget` uses the library only and sends no request. It needs the exact title or the number that `library` shows. In a terminal it asks before it removes the stored chapters. The book file stays, and the message gives its path |

### E3. Modules

| File | Job | Status |
|---|---|---|
| `src/lightnovel_get/model.py` | Typed data. No disk and no terminal code | change |
| `src/lightnovel_get/fetch.py` | The only HTTP client | change |
| `src/lightnovel_get/sources/__init__.py` | The `Source` and `Searchable` protocols, the errors, the registry | change |
| `src/lightnovel_get/sources/novelfull.py` | The Novelfull adapter | change |
| `src/lightnovel_get/toc.py` | Pure planning of list pages | new |
| `src/lightnovel_get/store.py` | The SQLite library | new |
| `src/lightnovel_get/epub.py` | The `Book` value, its plan and its writer | change |
| `src/lightnovel_get/run.py` | One run of one novel, with no terminal code | new |
| `src/lightnovel_get/lookup.py` | From typed text to a novel | new |
| `src/lightnovel_get/cli.py` | Arguments, verbs, questions, output, exit codes | change |
| `tests/fixture_site.py` | A local site with invented pages, a request log and planned faults | new |
| `tests/live_cli.py` | Starts the real command against the local site | new |

`cli` calls `lookup` and `run`. `run` calls a `Source`, `toc`, `store` and `epub`. A `Source` calls `fetch`.

### E4. model.py

```python
SELECTION_FORMS = "all, or a list such as 1-50, 60, 100-, -20"     # today

class Access(StrEnum):
    FREE = "free"
    LOCKED = "locked"

@dataclass(frozen=True)
class Novel:                     # today, without chapter_count
    title: str
    url: str                     # canonical: https, no "www.", no query, no fragment
    authors: tuple[str, ...]
    genres: tuple[str, ...]
    status: str | None
    description: str
    cover_url: str | None
    source: str

@dataclass(frozen=True)
class ChapterRef:                # today it has number, title, url
    key: str                     # the URL path, or the site chapter id. Never a position
    url: str
    title: str
    access: Access = Access.FREE

@dataclass(frozen=True)
class Listed:
    refs: tuple[ChapterRef, ...]

@dataclass(frozen=True)
class Paged:
    page_size: int
    page_count: int
    first_page: tuple[ChapterRef, ...]
    last_page: tuple[ChapterRef, ...]
    read_page: Callable[[int], tuple[ChapterRef, ...]] = field(compare=False, repr=False)

Toc = Listed | Paged
def toc_total(toc: Toc) -> int: ...

class State(StrEnum):
    PENDING = "pending"
    DONE = "done"
    LOCKED = "locked"
    FAILED = "failed"

def on_listed(state: State | None, access: Access) -> State: ...

@dataclass(frozen=True)
class Cover:                     # today in epub.py, with data and file_name
    data: bytes
    media_type: str              # from the first bytes of the data
    @property
    def file_name(self) -> str: ...      # "cover.jpg", "cover.png", "cover.gif" or "cover.webp"

class SelectionError(ValueError): ...                     # today
@dataclass(frozen=True)
class ChapterSelection:                                    # today
    spans: tuple[tuple[int, int | None], ...]
    @classmethod
    def parse(cls, text: str) -> ChapterSelection: ...    # today. A number of more than 7 digits is a SelectionError
    def resolve(self, count: int) -> list[int]: ...       # today
    def label(self) -> str: ...                           # "all" or "1-50, 60, 100-"
    @property
    def is_open(self) -> bool: ...                        # the last span has no end
def format_ranges(numbers: Iterable[int]) -> str: ...    # today
```

`Chapter` of today is removed. `on_listed` is total.

| The list says | State before | State after |
|---|---|---|
| free | none, `PENDING` | `PENDING` |
| free | `LOCKED` | `PENDING` |
| free | `FAILED` | `FAILED` |
| locked | none, `PENDING`, `FAILED`, `LOCKED` | `LOCKED` |
| free or locked | `DONE` | `DONE` |

`Store.save_body` sets `DONE`. `Store.save_failure` sets `FAILED`. There is no state for a chapter in flight, so a chapter in flight at a crash is still `PENDING`.

### E5. fetch.py

```python
MIN_DELAY = 0.5

class FetchError(Exception): ...            # today: (url, reason)
class NotFoundError(FetchError): ...        # today
class BlockedError(FetchError): ...         # the run stops at once
class BotCheckError(BlockedError): ...      # today, now under BlockedError
class LoginWallError(BlockedError): ...
class RobotsError(BlockedError): ...
class HostBusyError(FetchError): ...

@dataclass(frozen=True)
class Retry:
    wait: float | None           # the seconds that the site asks for, or None

def classify(status: int, headers: Mapping[str, str], requested: str, final: str, head: str) -> FetchError | Retry | None: ...
def parse_retry_after(value: str | None, now: datetime) -> float | None: ...

@dataclass(frozen=True)
class Waiting:
    url: str
    seconds: float
    reason: str

class Fetcher:                              # today
    def __init__(self, delay: float = 1.0, timeout: float = 30.0, retries: int = 3,
                 sleep: Callable[[float], None] = time.sleep, *,
                 clock: Callable[[], float] = time.monotonic, max_wait: float = 120.0,
                 lock_dir: Path | None = None,
                 on_wait: Callable[[Waiting], None] | None = None) -> None: ...
    def text(self, url: str) -> str: ...        # today
    def content(self, url: str) -> bytes: ...   # today
    def close(self) -> None: ...
```

The first four parameters keep today's names and order. `delay` now means the least time between the starts of two requests to one host.

`classify` is pure and its order is fixed.

1. The header `cf-mitigated` with the value `challenge`, or a 403 or 503 whose body starts with a challenge page, gives `BotCheckError`.
2. A final address whose path has `/login` or `/auth`, when the requested path did not, gives `LoginWallError`.
3. 429 or 503 gives `Retry` with the `Retry-After` value.
4. Another 5xx gives `Retry(None)`.
5. 404 gives `NotFoundError`.
6. Another 4xx gives `FetchError`.
7. Each other answer gives `None`.

A `Retry` waits the seconds of the site, or 1, 2 and 4 seconds when the site gives none. A wait above `max_wait` stops the run with `FetchError` and the time to wait.

The first request to a host does two things first. It takes the host lock when `lock_dir` is given, which is `fcntl.flock(LOCK_EX | LOCK_NB)` on the open file `<lock_dir>/<host>.lock`. The file stays open until `close`, and the kernel releases the lock when the process ends. A lock that another run holds gives `HostBusyError`. Then it reads `/robots.txt` through the same client and gives the lines to `urllib.robotparser.RobotFileParser.parse`. A 4xx answer for robots.txt permits each path. A 5xx answer or no connection gives `RobotsError`. A path for which `RobotFileParser.can_fetch` gives False for the agent name `lightnovel-get` gives `RobotsError` with no request.

### E6. sources

```python
class SourceError(Exception): ...           # today
class ParseError(SourceError): ...          # today: (url, reason)

@dataclass(frozen=True)
class Hit:
    title: str
    url: str
    source: str
    authors: tuple[str, ...] = ()
    latest: str = ""                        # the text of the latest chapter that the site shows

class Source(Protocol):                     # today, with url_for, novel and chapters
    name: str                                                 # today
    def matches(self, url: str) -> bool: ...                  # today
    def novel(self, url: str) -> tuple[Novel, Toc]: ...       # today it returns Novel
    def chapter(self, ref: ChapterRef) -> str: ...            # the raw content element
    def clean(self, raw: str, url: str) -> str: ...           # pure. ParseError when no text stays

@runtime_checkable
class Searchable(Protocol):
    def search(self, query: str) -> Sequence[Hit]: ...        # one request

def default_sources(fetcher: Fetcher) -> tuple[Source, ...]: ...        # today
def source_for(url: str, sources: Sequence[Source]) -> Source: ...      # today
def source_named(name: str, sources: Sequence[Source]) -> Source: ...   # today

class NovelfullSource:                      # today. Implements Source and Searchable
    name = "novelfull"
    def __init__(self, fetcher: Fetcher, base_url: str = "https://novelfull.com") -> None: ...   # today
def parse_novel_page(html: str, url: str) -> NovelPage: ...                 # today. NovelPage.links holds ChapterRef
def parse_chapter_links(html: str, url: str) -> tuple[ChapterRef, ...]: ... # today it returns ChapterLink
def extract_chapter(html: str, url: str) -> str: ...                        # the first half of parse_chapter_content
def parse_search(html: str, url: str) -> tuple[Hit, ...]: ...
```

`ChapterLink` of today is removed. `parse_chapter_content` of today splits into `extract_chapter` and `NovelfullSource.clean`. `Source.chapters` is removed in the pull request that adds `Source.chapter`. `Source.url_for`, `_APOSTROPHES`, `_NOT_SLUG` and `cli._locate` are removed in the pull request that adds the lookup by name.

Novelfull facts, measured on 2026-12-04. The list has 50 links for each page in `ul.list-chapter`, and page N is `<novel address>?page=N`. The chapter text is in `div#chapter-content`. The chapter key is the URL path. Search is `GET /search?keyword=<query>` with 20 results for each page. A result row is `div.list-truyen div.row`, with the title link `h3.truyen-title a`, the author in `span.author` and the latest chapter in `span.chapter-text`.

### E7. toc.py

```python
@dataclass(frozen=True)
class ReadPages:
    pages: tuple[int, ...]       # never 1 and never page_count, because the Paged value has both
@dataclass(frozen=True)
class ReadAll: ...
PagePlan = ReadPages | ReadAll

def page_of(position: int, page_size: int) -> int: ...
def place(pages: Mapping[int, Sequence[ChapterRef]], page_size: int) -> dict[int, ChapterRef]: ...
def plan_pages(snapshot: Mapping[int, str], toc: Paged, wanted: Sequence[int]) -> PagePlan: ...
```

`plan_pages` rules.

- An empty snapshot gives `ReadPages` for the pages that hold wanted positions.
- The snapshot and the site agree when each position that both have holds the same key, and no stored position is above the new total. The fresh first page and last page are compared in this way.
- When they agree, the plan is `ReadPages` for the pages that hold wanted positions that the snapshot does not have. When `page_count` changed, the plan also has the page of the highest stored position, so that this page is compared too.
- When they disagree, the plan is `ReadAll`.

`place` keeps the first occurrence of a key and numbers the references from 1 with no gap. The total of a full read is the size of its result, not `toc_total`.

A known gap stays. An insertion and a removal in the middle of a long list, with no change on the first page, the last page or a page that the run reads, is not seen until the next full read.

### E8. store.py

```python
def default_home() -> Path: ...

@dataclass(frozen=True)
class NovelRecord:
    id: int
    novel: Novel
    total: int
    book_path: Path | None
    book_selection: ChapterSelection | None
    book_fingerprint: str | None
    checked_at: datetime | None

@dataclass(frozen=True)
class StoredChapter:
    key: str
    url: str
    title: str
    position: int | None         # None when the site list does not have the chapter now
    seq: int
    state: State
    attempts: int
    last_error: str | None

@dataclass(frozen=True)
class TocDiff:
    added: tuple[int, ...]       # positions of new keys
    inserted: tuple[int, ...]    # the part of added that is before a stored chapter
    unlocked: tuple[int, ...]
    gone: int                    # stored keys that a full list does not have now

class Shifted(Exception): ...    # the stored list and the site list disagree

class Store:
    @classmethod
    def open(cls, home: Path) -> Store: ...
    def close(self) -> None: ...
    def novels(self) -> list[NovelRecord]: ...
    def novel_at(self, url: str) -> NovelRecord | None: ...
    def novel_for(self, text: str) -> NovelRecord | None: ...
    def remember(self, novel_id: int, text: str) -> None: ...
    def save_novel(self, novel: Novel, total: int, now: datetime) -> NovelRecord: ...
    def save_cover(self, novel_id: int, url: str, cover: Cover | None) -> None: ...
    def cover(self, novel_id: int) -> Cover | None: ...
    def snapshot(self, novel_id: int) -> dict[int, str]: ...
    def sync_toc(self, novel_id: int, placed: Mapping[int, ChapterRef], complete: bool) -> TocDiff: ...
    def chapters(self, novel_id: int) -> list[StoredChapter]: ...
    def save_body(self, novel_id: int, key: str, raw: str, now: datetime) -> None: ...
    def save_failure(self, novel_id: int, key: str, reason: str) -> None: ...
    def bodies(self, novel_id: int) -> Iterator[tuple[str, str]]: ...
    def set_book(self, novel_id: int, path: Path, selection: ChapterSelection) -> None: ...
    def mark_written(self, novel_id: int, fingerprint: str) -> None: ...
    def forget(self, novel_id: int) -> None: ...
```

```sql
PRAGMA user_version = 1;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE novel(
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL, info TEXT NOT NULL, total INTEGER NOT NULL,
  cover_url TEXT, cover BLOB, cover_media_type TEXT,
  book_path TEXT, book_selection TEXT, book_fingerprint TEXT, checked_at TEXT);
CREATE TABLE alias(
  text TEXT PRIMARY KEY,
  novel_id INTEGER NOT NULL REFERENCES novel(id) ON DELETE CASCADE);
CREATE TABLE chapter(
  novel_id INTEGER NOT NULL REFERENCES novel(id) ON DELETE CASCADE,
  key TEXT NOT NULL, seq INTEGER NOT NULL, position INTEGER,
  title TEXT NOT NULL, url TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('pending','done','locked','failed')),
  raw BLOB, sha256 TEXT, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, fetched_at TEXT,
  PRIMARY KEY (novel_id, key), UNIQUE (novel_id, seq), UNIQUE (novel_id, position),
  CHECK ((state = 'done') = (raw IS NOT NULL)));
```

- `save_body` is one transaction that sets `state`, `raw`, `sha256` and `fetched_at` together.
- `save_failure` adds 1 to `attempts` and sets `last_error`. It does not change a `DONE` row.
- `sync_toc` is one transaction. A new key gets `seq = max(seq) + 1` and its state from `on_listed`.
- With `complete=True` it first sets each `position` of the novel to NULL, then writes each reference with its position. The run uses it for a `Listed` value and after `ReadAll`.
- With `complete=False` it writes only the given positions. If a given key is stored at a different position, or a given position holds a different stored key, it writes nothing and raises `Shifted`. The run then reads each page and calls `sync_toc` with `complete=True`.
- `save_cover` with `None` records that the cover at that address failed, so the next run asks again only when `Novel.cover_url` changed.
- `novel_for` and `remember` use the text after lower case, no punctuation and no leading `the`, `a` or `an`.

### E9. epub.py

```python
@dataclass(frozen=True)
class BookChapter:
    file_name: str               # "chapter-{seq:05d}.xhtml"
    title: str
    body: str                    # the cleaned XHTML fragment, or the text of a note page

@dataclass(frozen=True)
class Book:
    identifier: str              # the novel URL, or "{url}#chapters={label}" for a part
    title: str
    language: str
    authors: tuple[str, ...]
    genres: tuple[str, ...]
    status: str | None
    description: str
    source_url: str
    cover: Cover | None
    chapters: tuple[BookChapter, ...]
    total: int                   # the chapter count of the novel on the site

def cover_from_bytes(data: bytes) -> Cover | None: ...     # JPEG, PNG, GIF or WebP by the first bytes
def xml_safe(text: str) -> str: ...                        # removes the characters that XML 1.0 forbids
def book_path(output: Path, title: str, selection: ChapterSelection) -> Path: ...
def plan_book(record: NovelRecord, rows: Sequence[StoredChapter], cleaned: Mapping[str, str],
              selection: ChapterSelection, cover: Cover | None) -> Book | None: ...
def fingerprint(book: Book) -> str: ...                    # sha256 of each field of the book and the package version
def read_identity(path: Path) -> tuple[str, int] | None: ...   # the identifier and the chapter file count of an EPUB
def write_epub(book: Book, path: Path) -> None: ...        # today it takes novel, chapters, cover, path
```

- `plan_book` is pure and returns `None` when no selected chapter is `DONE`. `cleaned` maps a key to its cleaned text. A key that is absent from `cleaned` gets a note page, by rule R6.
- Listed chapters go in position order. A stored chapter with no position goes before the first listed chapter that has a higher `seq`.
- `write_epub` builds the EbookLib book, then runs `writer = _DeflatedWriter(file, book, options)`, `writer.process()` and `writer.write()`. `ebooklib.epub.write_epub` cannot take a subclass.
- `_DeflatedWriter.zipinfo` sets `compress_type = zipfile.ZIP_DEFLATED`. The `mimetype` entry stays first and stored.
- The cover is set with `book.set_cover(cover.file_name, cover.data, create_page=False)`. The lines at `epub.py:45-47` and the `"cover"` spine entry at `epub.py:74` go away, so the front of each book is `title.xhtml` and `nav.xhtml`.
- Each string that goes into the book passes `xml_safe`.
- The write goes to an open file `.<name>.part`, then `flush`, `os.fsync`, `os.replace`, and an `fsync` of the folder. The `finally` clause removes the part file.
- Chapter file names sorted by name give the order in which the tool first saw the chapters. The reading order is the spine.

### E10. run.py

```python
@dataclass(frozen=True)
class NovelReady:
    title: str
    total: int
    stored: int
    locked: int
    todo: int
    diff: TocDiff
@dataclass(frozen=True)
class ListPage:
    page: int
    pages: int
@dataclass(frozen=True)
class ChapterStored:
    position: int
    title: str
    done: int
    todo: int
@dataclass(frozen=True)
class ChapterFailed:
    position: int
    title: str
    reason: str
@dataclass(frozen=True)
class Warned:
    text: str
@dataclass(frozen=True)
class BookSaved:
    path: Path
    chapter_count: int
    total: int
    size: int
    changed: bool
Event = NovelReady | ListPage | ChapterStored | ChapterFailed | Waiting | Warned | BookSaved

@dataclass(frozen=True)
class Blocked:
    error: BlockedError
@dataclass(frozen=True)
class Failed:
    error: FetchError
@dataclass(frozen=True)
class LayoutChanged:
    count: int
@dataclass(frozen=True)
class Interrupted: ...
StopReason = Blocked | Failed | LayoutChanged | Interrupted      # replaces the type Stop of cli.py

@dataclass(frozen=True)
class Context:
    store: Store
    fetcher: Fetcher
    sources: Sequence[Source]
    on_event: Callable[[Event], None]
    now: Callable[[], datetime]

@dataclass(frozen=True)
class Opened:
    source: Source
    record: NovelRecord
    toc: Toc

@dataclass(frozen=True)
class NovelResult:
    title: str
    done: int
    locked_positions: tuple[int, ...]
    failed: tuple[tuple[int, str], ...]
    book: BookSaved | None
    stop: StopReason | None

def open_novel(source: Source, url: str, ctx: Context) -> Opened: ...
def download(opened: Opened, selection: ChapterSelection, path: Path, ctx: Context) -> NovelResult: ...
def update_all(ctx: Context) -> list[NovelResult]: ...
def exit_code(results: Sequence[NovelResult]) -> int: ...
```

`open_novel` reads the novel page and saves the novel row. It gets the cover when the store has none for this cover address. A failure raises, as today. The command line then shows the novel and asks its questions.

The steps of `download`. Each step reads the state that exists, so a second run after a stop at any point gives the same end state.

1. `store.set_book` when the selection is open.
2. Bring the stored list in step with the site. `Listed` goes to `sync_toc` with `complete=True`. `Paged` goes through `toc.plan_pages`, `toc.place` and `sync_toc`, and through a full read after `Shifted`.
3. Emit `NovelReady`.
4. Fetch the selected `PENDING` chapters in position order, then the selected `FAILED` chapters. For each one, `source.chapter(ref)`, then `source.clean` as a check, then `store.save_body`. The rules R9, R10 and R12 decide what a failure does.
5. Clean each stored body, make the `Book` with `plan_book`, and write it by rule R4. Then `store.mark_written`.

`update_all` runs `open_novel` and `download` for each novel that has a remembered book, with its remembered selection and path.

### E11. lookup.py and cli.py

```python
@dataclass(frozen=True)
class InLibrary:
    record: NovelRecord
@dataclass(frozen=True)
class AtUrl:
    source: Source
    url: str
@dataclass(frozen=True)
class Candidates:
    query: str
    hits: tuple[Hit, ...]        # ranked, at most 5. A hit that is in the library comes first
@dataclass(frozen=True)
class NotFound:
    query: str
    tried: tuple[str, ...]
Resolution = InLibrary | AtUrl | Candidates | NotFound

def find(text: str, store: Store, sources: Sequence[Source], source_name: str | None) -> Resolution: ...
def norm(text: str) -> str: ...                             # pure
def rank(query: str, hits: Sequence[Hit]) -> list[Hit]: ... # pure, difflib
def relaxed_queries(query: str) -> list[str]: ...           # pure. At most 2 queries, the longest word first
```

`find` treats a text with `://`, or a text whose host belongs to a source, as an address. For a name it changes `-` and `_` to spaces, asks the library by rule R18, then calls `search` of each `Searchable` source, then the relaxed queries.

```python
VERBS = ("get", "update", "library", "forget")

@dataclass(frozen=True)
class GetCommand:
    novel: str | None
    chapters: ChapterSelection | None
    output: Path | None
    source: str | None
    delay: float
@dataclass(frozen=True)
class UpdateCommand:
    delay: float
@dataclass(frozen=True)
class LibraryCommand: ...
@dataclass(frozen=True)
class ForgetCommand:
    novel: str
Command = GetCommand | UpdateCommand | LibraryCommand | ForgetCommand

def parse_command(argv: Sequence[str]) -> Command: ...      # pure. No request
def main(argv: Sequence[str] | None = None, *,          # today, with argv and make_sources
         make_sources: Callable[[Fetcher], Sequence[Source]] = default_sources,
         home: Path | None = None) -> int: ...
class ConsoleSink:
    def __call__(self, event: Event) -> None: ...
def choose(hits: Sequence[Hit], out: Console) -> Hit | None: ...
```

Removed from `cli.py` over the pull requests. `_continue_command`, `_download`, the progress part of `_target`, `_locate`, and the type `Stop`.

### E12. The texts

The titles in these texts are invented. The first two are in the test fixtures of the repository.

```text
$ lightnovel-get lantern archivst
Novelfull has no title "lantern archivst". Results for "lantern":
  1  The Lantern Archivist     Mira Okonkwo-Vale   Chapter 412
  2  Lantern of the Archive    Tomas Reyes         Chapter 95
Which novel? Type a number, or press Enter for 1:
Chapters to download: all, or a list such as 1-50, 60, 100-, -20.
Chapters (all):
The Lantern Archivist: 412 chapters to download (about 7 minutes).
Chapters ━━━━━━━━━━╸━━━━━━━━━━━━━━━ 180/412
^C
Stopped. 180 of 412 chapters are stored on this computer.
Saved ~/Books/The Lantern Archivist.epub (180 of 412 chapters, 1.4 MB)
To get the other 232 chapters, type the same command again.

$ lightnovel-get lantern archivst
The Lantern Archivist (in your library): 232 of 412 chapters to download (about 4 minutes).
Chapters ━━━━━━━━━━━━━━━━━━━━━━━━━━ 412/412
Saved ~/Books/The Lantern Archivist.epub (412 of 412 chapters, 3.1 MB)
To get new chapters later, type: lightnovel-get update

$ lightnovel-get update
Checking 2 novels in your library...
The Lantern Archivist: 6 new chapters (413-418).
Saved ~/Books/The Lantern Archivist.epub (418 of 418 chapters, 3.2 MB)
Dust and Brass: no new chapters. The book did not change.

$ lightnovel-get library
  #  Title                   Source      Stored    Locked  Book
  1  The Lantern Archivist   novelfull   418/418   0       ~/Books/The Lantern Archivist.epub
  2  Dust and Brass          novelfull   12/12     0       ~/Books/Dust and Brass.epub

$ lightnovel-get forget dust and brass
Remove "Dust and Brass" and its 12 stored chapters from the library?
The book ~/Books/Dust and Brass.epub stays. [y/N]: y
Removed "Dust and Brass" from the library.
```

| Moment | Text |
|---|---|
| A network failure stops the run | `Chapter 37 stopped the run. The request for <address> failed: HTTP 503 (after 4 attempts).` then the `Saved` line, then `To get the other 376 chapters, type the same command again.` |
| A chapter page has no text | `Chapter 37 has no text on the site. The book has a note in its place.` |
| Five page failures in a row | `5 chapters in a row had no text. The page layout of novelfull.com has probably changed, and this version of the tool cannot read it.` |
| A bot check | `novelfull.com returned a bot check. This tool does not go around bot checks. Try again later.` |
| A login page | `novelfull.com asks for a login. This tool does not log in.` |
| robots.txt disallows | `The robots.txt file of novelfull.com does not permit this address. The tool stops.` |
| The site asks for a wait | `novelfull.com asks for a wait of 30 seconds.` |
| A second run on the same host | `A second lightnovel-get run uses novelfull.com now. Wait until it ends, then type the same command again.` |
| Locked chapters | `71 chapters are locked on the site (110-180). This tool does not get locked chapters. A later run gets them when the site frees them.` |
| The site inserted a chapter | `The site added 1 chapter before chapter 40. The book has it in the correct place.` |
| The site removed chapters | `40 chapters are no longer on the site. The book keeps them.` |
| A file that the tool did not write | `~/Books/The Lantern Archivist.epub exists and this tool did not write it for this novel. Replace it? [y/N]` and, with no terminal, `Give a different path with -o.` |
| A smaller book | `~/Books/The Lantern Archivist.epub has 412 chapters and the new book has 20. The file was not replaced.` |
| No hit | `Novelfull has no novel that matches "xyz". Examine the spelling, or paste the address of the novel from your browser.` |
| Two hits and no terminal | The numbered list, then `Give the address of the novel.` |
| `forget` with no match | `No novel "me not" is in your library. To download a novel with the name "forget me not", type: lightnovel-get get forget me not` |
| A new `-o` | `The book is now at ~/Novels/The Lantern Archivist.epub. The old file ~/Books/The Lantern Archivist.epub stays.` |
| An empty library | `Your library is empty. To download a novel, type: lightnovel-get NAME` |

### E13. Patterns

| Pattern | The problem in the code of today | Where | Tag |
|---|---|---|---|
| Strategy | Each site lists and reads chapters in its own way. One interface hides that | `sources/__init__.py:23-43` | in the code today, changed in PR4 |
| Adapter | A site gives HTML. The core uses `Novel` and `ChapterRef` | `sources/novelfull.py:40-96` | in the code today |
| Registry | The core finds the source for an address with no branch for each site | `sources/__init__.py:46-68` | in the code today |
| Value object | Data that cannot change after it is made | `model.py:13-36` | in the code today |
| Tagged union | A list is `Listed` or `Paged`. One `match` in the core replaces page arithmetic in each adapter | `sources/novelfull.py:84-89` | PR4 |
| Policy as a pure function | The retry rules, the status rules and the bot check are mixed with the network call | `fetch.py:52-79` | PR3 |
| Repository | No byte is on disk before the end of a run | `cli.py:308-326`, `cli.py:139-142` | PR5 |
| State machine | A chapter is done or not, and a stop is an exception. Locked and failed have no place | `cli.py:137-138` | PR5 |
| Builder | The writer makes the book from loose arguments in one step | `epub.py:29-88` | PR2 and PR6 |
| Facade | The run logic is in the terminal code | `cli.py:73-170` | PR6 |
| Observer | The progress bar is built in the download loop | `cli.py:305-326` | PR6 |
| Template method | A second site with the layout of Novelfull would copy the adapter | `sources/novelfull.py` | later, with the second site of one layout family |
| Strategy for writers | A second output format | `cli.py:142` | later, with the first request for a second format |
| Decorator around the client | A browser that needs the same interval and the same checks | `fetch.py` | later, only if a site needs a browser |
| Plugin discovery | Other persons ship adapters as packages | none | not used. One owner, and an explicit list is easier to read |
| Singleton | One shared store or client | none | not used. `Context` passes them, so tests give their own |
| Abstract factory | Families of related objects | none | not used. No such family exists |
| Command objects with undo | Queued or reversible actions | none | not used. A verb calls a function |
| Event bus | Many unknown listeners | none | not used. One callback is sufficient |
| Reactor and scheduler | Many pages at the same time, as in Scrapy | none | not used. The interval sets the speed, so one loop is sufficient |

### E14. Not in this plan

- An adapter for a second site. The owner has not chosen the site. fenrirealm.com is out, because the site protects its chapter text. The design page shows that later adapter as the class `SecondSiteSource`.
- A `Chain` list form for a site with no chapter list. It adds a third member to `Toc`, a value with the next address as the result of `Source.chapter`, and a `LockedError` path.
- Images in chapters, an own EPUB writer, volumes, a file with only the new chapters, a config file, a `--json` mode, delivery to a reader, a schedule, a browser, and a catalogue crawl.

## Appendix F. Tests of today that each pull request changes

A review agent read each test file at commit `5079940` and made this list. A test that is not in the list stays as it is.

| PR | File | Tests |
|---|---|---|
| PR2 | `tests/test_epub.py` | Each of the 8 tests builds a `Book`. Delete `test_cover_page_is_in_the_reading_order`. Rewrite `test_metadata_cover_and_spine_are_read_back` and `test_failed_write_keeps_the_existing_file` |
| PR2 | `tests/test_cli.py` | `test_cover_is_downloaded_into_the_book` |
| PR3 | `tests/test_fetch.py` | The 7 tests that read `server.paths`, which are `test_bot_check_raises_after_exactly_one_request`, `test_bot_check_header_wins_over_a_retryable_status`, `test_server_error_then_success_returns_the_page`, `test_too_many_requests_is_retried`, `test_not_found_raises_without_a_retry`, `test_plain_forbidden_is_a_fetch_error_and_not_a_bot_check` and `test_repeated_server_errors_stop_after_the_retry_limit`. Also `test_refused_connection_raises_fetch_error` and `test_delay_is_slept_between_requests_but_not_before_the_first` |
| PR3 | `tests/test_cli.py` | `test_cover_is_downloaded_into_the_book` and `test_failed_cover_download_gives_a_warning_and_a_book_without_cover` |
| PR4 | `tests/test_novelfull.py` | Rename the 3 `test_chapter_count_*` tests for `toc_total`. Change `test_chapters_requests_only_the_needed_list_pages_and_yields_in_order`, `test_chapters_are_fetched_lazily`, `test_chapter_content_has_no_ads_scripts_or_attributes`, `test_missing_chapter_content_is_a_parse_error`, `test_chapter_with_only_ads_is_a_parse_error` and `test_chapter_number_past_the_list_page_is_a_parse_error` to `chapter` and `clean`. Each other `novel()` test takes the tuple |
| PR4 | `tests/test_cli.py` | `FakeSource`, `OtherSource` and `a_novel` change, which touches each test of the file |
| PR6 | `tests/test_cli.py` | Delete `test_continue_command_for_a_named_file_names_a_new_file`. Rewrite `test_failure_on_a_middle_chapter_saves_the_done_chapters_and_prints_the_rest`, `test_failure_on_the_first_chapter_saves_nothing`, `test_bot_check_during_the_download_saves_the_done_chapters`, `test_ctrl_c_after_a_chapter_saves_the_done_chapters_and_returns_130` and `test_ctrl_c_before_a_chapter_is_done_saves_nothing_and_returns_130`. Change `test_terminal_asks_before_an_overwrite`, `test_terminal_overwrites_after_a_yes` and `test_existing_file_is_overwritten_when_stdin_is_not_a_terminal` for rule R8 |
| PR8 | `tests/test_cli.py` | `test_novel_name_goes_to_the_first_source_by_default`, `test_novel_name_goes_to_the_named_source`, `test_novel_that_does_not_exist_returns_1`, `test_terminal_prompts_for_the_novel_and_the_chapters`, and the case with `--source nowhere` of `test_usage_errors_return_2_and_make_no_request` |
| PR8 | `tests/test_novelfull.py` | Delete `test_url_for_builds_the_novel_address_from_a_name`. Change `test_registry_finds_a_source_by_address_and_by_name` |
