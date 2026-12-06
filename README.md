# lightnovel-get

`lightnovel-get` downloads a web novel and writes it as a compressed EPUB file. The EPUB has the cover image, the author, the genres, the description, and a contents list. It opens at the title page.

Novelfull is the only source now. Download only the novels that you have the right to read offline.

## Install

You need [uv](https://docs.astral.sh/uv/) and Python 3.13.14 or later.

To install the command from a clone of this repository, run this command:

```bash
uv tool install .
```

To run the tool from the clone with no install, put `uv run` before each command:

```bash
uv run lightnovel-get --help
```

## Download a novel

To answer questions in the terminal, run the command with no arguments:

```bash
lightnovel-get
```

The tool asks for the novel name or the novel address. It shows the title, the author, the status, the genres, and the chapter count. Then it asks which chapters you want and shows a progress bar during the download.

To skip the questions, give the values as arguments:

```bash
lightnovel-get "Martial World" --chapters 1-50 --output ~/Books
```

```bash
lightnovel-get https://novelfull.com/martial-world.html --chapters 100- --output ~/Books/mw-part-2.epub
```

When the input is not a terminal, the tool asks no questions. A missing `--chapters` then means all chapters.

## Options

| Option | Meaning | Default |
|---|---|---|
| `NOVEL` | The novel address, or the novel name as the site writes it. | The tool asks. |
| `-c`, `--chapters SPEC` | The chapters to download. | `all` |
| `-o`, `--output PATH` | A directory, or a file path that ends in `.epub`. | The current directory |
| `--source NAME` | The site to use for a novel name. | `novelfull` |
| `--delay SECONDS` | The least time from the start of one request to the start of the next. For a site that is not on your computer, the tool uses 0.5 seconds or more, and the `Crawl-delay` of its robots.txt file if that is longer. The tool rounds a `Crawl-delay` with a fraction up to whole seconds. | `1.0` |
| `--version` | Print the version. | |

The default file name is `<Title>.epub` for the full novel and `<Title> (<chapters>).epub` for a part.

## Select chapters

Chapter numbers are positions in the chapter list of the site. They start at 1. A prologue is usually number 1, so "Chapter 1" can be number 2.

| SPEC | Chapters |
|---|---|
| `all` | Every chapter |
| `7` | Chapter 7 |
| `1-50` | Chapters 1 to 50 |
| `100-` | Chapter 100 to the last chapter |
| `-20` | Chapters 1 to 20 |
| `1-50, 60, 100-` | A list of the forms above |

A range that ends after the last chapter stops at the last chapter.

## If a download stops

A failed chapter or Ctrl-C stops the download. The tool then writes an EPUB with the chapters that it has, and prints the command that downloads the remaining chapters:

```text
Chapter 37 stopped the run. The request for https://novelfull.com/... failed: HTTP 503 (after 4 attempts).
Saved Martial World (30-36).epub (7 chapters, 215.9 kB)
To continue with the remaining chapters, run this command:
lightnovel-get https://novelfull.com/martial-world.html --chapters '37-40, 60, 100-2276'
```

The tool tries a timeout, a failed connection, HTTP 429, and HTTP 5xx three more times. Before each new try, it waits 1, 2, and then 4 seconds. An HTTP 429 or 503 answer can ask for a different wait in its `Retry-After` header. The tool reads that value as a whole number of seconds, or as an HTTP date when the answer also has a `Date` header. For each other value, the tool uses its own waits. When the site asks for a wait, the tool waits that time and shows the wait:

```text
novelfull.com asks for a wait of 30 seconds.
```

A wait of more than 120 seconds stops the download.

Before the first request to a site, the tool reads the robots.txt file of the site. The tool follows a redirect as a new request. For a new site, it reads the robots.txt file first. Then it obeys the rules of that file and waits the interval. It follows 5 redirects for one address at most.

The tool stops at once, with no second try, when it finds one of these. The cover has exceptions, which come after the table.

| The tool finds | The message |
|---|---|
| A bot check, by the `cf-mitigated` header or by a challenge page | `novelfull.com returned a bot check. This tool does not go around bot checks. Try again later.` |
| A redirect to a login page | `novelfull.com asks for a login. This tool does not log in.` |
| A robots.txt rule for the address | `The robots.txt file of novelfull.com does not permit this address. The tool stops.` |
| A robots.txt file that the site cannot send (HTTP 5xx or no connection) | `The robots.txt file of novelfull.com could not be read: HTTP 503. The tool stops.` |

The tool asks for the cover before the chapters. For the cover, these do not stop the run. The tool shows a warning, writes the book with no cover, and sends no more requests for the cover:

- The robots.txt file does not permit the cover address, or the tool cannot read the robots.txt file of the cover host.
- A host that is not the host of the novel returns a bot check or a login page for the cover.

A bot check or a login page for the cover from the host of the novel stops the run, as for a chapter.

| Exit code | Meaning |
|---|---|
| 0 | The EPUB has every selected chapter. |
| 1 | The download failed or stopped early. |
| 2 | An argument is not valid. |
| 130 | You pressed Ctrl-C. |

## Read the EPUB

The book starts with a title page and a contents page, and then the chapters. The book has no cover page. A reader shows the cover image in its library view.

The tool accepts a JPEG, PNG, GIF or WebP cover image. It gets the image type from the image data, not from the address. If the cover download fails, or the file is not one of these images, the tool shows a warning and writes the book with no cover. The exception is a bot check or a login page from the host of the novel, which stops the run. See [If a download stops](#if-a-download-stops).

The tool removes the characters that XML does not permit, such as control characters, from the titles and the text. The tool writes the book to a temporary file and then replaces the old file. If the write fails, the old file stays as it was.

[Foliate](https://johnfactotum.github.io/foliate/) on Linux and [Lithium](https://play.google.com/store/apps/details?id=com.faultexception.reader) on Android open EPUB files.

## Develop

Run the tests:

```bash
uv run pytest
```

The tests use invented pages and a server on `127.0.0.1`. They send no request to a real site.

| Module | Job |
|---|---|
| `src/lightnovel_get/model.py` | The `Novel`, `ChapterRef`, `Chapter`, and `ChapterSelection` types |
| `src/lightnovel_get/fetch.py` | The HTTP client with the delay, the retries, and the bot check error |
| `src/lightnovel_get/sources/` | One module for each site, and the `Source` protocol |
| `src/lightnovel_get/epub.py` | The EPUB writer |
| `src/lightnovel_get/cli.py` | The arguments, the questions, and the progress bar |

To add a site, write a class in `src/lightnovel_get/sources/` that has the members of the `Source` protocol. Then add the class to `default_sources` in `src/lightnovel_get/sources/__init__.py`. `NovelfullSource` in `src/lightnovel_get/sources/novelfull.py` is the example.
