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

Type the name of the novel after the command. You do not need quotes:

```bash
lightnovel-get the lantern archivist
```

The tool looks for the name in its library first. The library has each novel that you downloaded before. To compare the texts, the tool makes these changes to the name, to each title and to each text that you typed before: the Unicode form NFKC, lower case, a space for each punctuation mark and symbol, and no `the`, `a` or `an` at the start. The name matches a novel when something of the name stays after these changes, and the name is then equal to the title of the novel or to a text that you typed before for that novel. A name of which nothing stays after these changes, such as `the` or `!!!`, matches no title and no remembered text, and the library does not remember it. When the name matches, the tool sends no search.

For each other name, the tool sends the name to the search of each site. A `-` or a `_` in the name becomes a space. When the search gives no result, and two different words or more stay after these changes, the tool tries shorter queries from the words of the name. If something of the name stays after these changes, and then exactly one result has a title that is equal to the name, the tool opens that novel and does not ask which novel you want. Each other result gives a numbered list of at most 5 results, and in a terminal the tool asks which novel you want:

```text
$ lightnovel-get lantern archivst
Novelfull has no title "lantern archivst". Results for "lantern":
  1  The Lantern Archivist     Mira Okonkwo-Vale   Chapter 412
  2  Lantern of the Archive    Tomas Reyes         Chapter 95
Which novel? Type a number, or press Enter for 1:
```

A result that is in your library has `(in your library)` after its title. When the page of the novel that you selected opens, the library remembers the text that you typed for that novel, if something of the text stays after these changes. After the library remembers a text, the same text finds that novel in the library the next time, unless a different library novel has that text as its title, and the tool sends no search and does not ask which novel you want.

When the input is not a terminal, the tool cannot ask. It then shows the list with the address of each result under it, and stops with exit code 2. Give the address of the novel in the next command.

When no query gives a result, the tool tells you to examine the spelling or to paste the address of the novel, and stops with exit code 1.

To use the address of the novel page, copy it from your browser. The address of a site of the tool can be with or without `https://`:

```bash
lightnovel-get https://novels.example/the-lantern-archivist.html --chapters 100- --output ~/Books
```

An address goes to its site with no search, and `--source` has no effect on it.

To search only one site, give its name with `--source`. The library match then looks only at the novels of that site:

```bash
lightnovel-get lantern archivst --source novelfull
```

To answer questions in the terminal, run the command with no arguments. The tool asks for the novel name or the novel address. A name that has only spaces, `-` and `_` counts as no name. Then the tool asks in a terminal, also again after such an answer, and stops with exit code 2 when the input is not a terminal. The tool shows the title, the author, the status, the genres, the chapter count, and the source of the novel, and a progress bar during the download.

When the selection is all chapters or has no end, such as `100-`, and the run stores one chapter or more, writes the book, and has no stop and no chapter with no text, the last line is `To get new chapters later, type: lightnovel-get --update`.

With no `--chapters`, the tool uses the selection of the book that the library remembers for the novel (see [The library folder](#the-library-folder)). When the library remembers no such book, the tool asks which chapters you want if the input is a terminal and the library has no chapter of the novel. In each other case the selection is all chapters.

## Options

The command has five forms:

```text
lightnovel-get [NOVEL ...] [-c SPEC] [-o PATH] [--source NAME] [--delay SECONDS]
lightnovel-get --update [--delay SECONDS]
lightnovel-get --list
lightnovel-get --forget NOVEL ...
lightnovel-get --version
```

The words and the options can come in any order. After `--`, each argument is a word of the novel name. A word such as `update` or `list` is a part of a novel name, not a flag.

| Option | Meaning | Default |
|---|---|---|
| `NOVEL` | The novel name, or the novel address. A name can be more than one word, with no quotes. | The tool asks when the input is a terminal. Else it stops with exit code 2. |
| `-c`, `--chapters SPEC` | The chapters for the book. | The remembered selection, else a question or `all`. See [Download a novel](#download-a-novel). |
| `-o`, `--output PATH` | A directory, or a file path that ends in `.epub`. | The current directory |
| `--source NAME` | Search only this site for a novel name. | Each site |
| `--delay SECONDS` | The least time from the start of one request to a host name to the start of the next request to that host name. For a host name that is not `localhost`, `127.0.0.1` or `::1`, the tool uses 0.5 seconds or more, and the `Crawl-delay` of its robots.txt file if that is longer. The tool rounds a `Crawl-delay` with a fraction up to whole seconds. A `Crawl-delay` of more than 120 seconds stops the run. | `1.0` |
| `--update` | Download the new chapters of each novel in the library. | |
| `--list` | Show the novels in the library. | |
| `--forget` | Remove a novel from the library, by its title or by its number in the table of `--list`. | |
| `--version` | Print the version. | |

Give only one of `--update`, `--list` and `--forget`. Apart from `--help` and `--version`, `--update` takes `--delay` and no other option, and `--list` and `--forget` take no option. For each other combination that has no `--help` and no `--version`, the tool shows the usage text and stops with exit code 2 before it opens the library.

For the default file name, see [The book file](#the-book-file).

### Update the library

`--update` examines each novel of the library, in the order of the table of `--list`:

```text
$ lightnovel-get --update
Checking 2 novels in your library...
The Lantern Archivist: 6 new chapters (121-126).
Saved ~/Books/The Lantern Archivist.epub (126 of 126 chapters, 760.2 kB)
Dust and Brass: no new chapters. The book did not change.
```

For each novel, `--update` uses the book path and the selection that the library remembers (see [The library folder](#the-library-folder)), and it asks no question. A novel with no remembered book gets one line, and the tool sends no request for it:

```text
Dust and Brass: no book to update. To make one, type: lightnovel-get https://novels.example/dust-and-brass.html
```

When the file at the book path is not a book that the tool wrote for that novel, the tool does not change the file. It names the file, and it continues with the next novel.

When the tool cannot examine the book path, for example because of the permissions of a folder, it sends no request for that novel, names the reason, and continues with the next novel:

```text
Dust and Brass: ~/Books/locked/Dust and Brass.epub cannot be read: Permission denied. The book was not updated.
```

Apart from a stop by Ctrl-C, the first line of each novel starts with its title. When an error stops a novel before its first line, that line has the title and the error. The tool then continues with the next novel. When a bot check, a login page, a robots.txt rule, or a second run that uses the host name stops a novel, the tool does not check the later novels on that host name in this run. It also does not check the later novels on the host name of the stopped novel, when a redirect sent the request of that novel to a different host name. When a bot check, a login page or a robots.txt rule stops the request for a cover at an address with a different scheme, host name or port from the novel address, the novel of that cover continues with no cover, and the host name of that address has the same effect: the tool does not check a later novel on it, and it sends no request for a later cover on it. Each later novel on such a host name gets one line:

```text
Dust and Brass: not checked. The tool sends no more requests to novels.example in this run.
```

Ctrl-C stops the update. The chapters that arrived stay in the library.

### Show the library

`--list` shows a table of the novels in the library. It sends no request.

```text
$ lightnovel-get --list
  #  Title                   Source      Stored    Locked  Book
  1  The Lantern Archivist   novelfull   126/126   0       ~/Books/The Lantern Archivist.epub
  2  Dust and Brass          novelfull   40/60     3       -
```

| Column | Meaning |
|---|---|
| `#` | The number of the novel for `--forget` |
| `Title` | The title of the novel |
| `Source` | The site of the novel |
| `Stored` | The chapters with stored text, then the chapter count of the novel. The count is the one that the tool last read from the site, or the count of the chapters in the library when that is larger. |
| `Locked` | The chapters that the site shows as locked |
| `Book` | The book path that the library remembers, or `-` |

When the library is empty, `--list` and `--update` print this sentence in place of the table or the update, and stop with exit code 0:

```text
Your library is empty. To download a novel, type: lightnovel-get NAME
```

### Remove a novel from the library

`--forget` removes a novel and its stored chapters from the library. Give the title of the novel or its number in the table of `--list`. The tool compares the title after the changes of [Download a novel](#download-a-novel). A text that you typed before for a novel does not find it here. When more than one novel has the title, give the number.

The tool asks before it removes the novel, and the default is No:

```text
$ lightnovel-get --forget dust and brass
Remove "Dust and Brass" and its 40 stored chapters from the library? [y/N]: y
Removed "Dust and Brass" from the library.
```

The book file stays. The question needs a terminal: when the input is not a terminal, the tool removes nothing and stops with exit code 2. The library file does not become smaller when you remove a novel.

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

The tool stores each chapter in the [library folder](#the-library-folder) when the chapter arrives. A network failure that stays after the retries, a bot check, a login page, a robots.txt rule, or Ctrl-C stops the download. The tool then writes the EPUB with the stored chapters of the selection, at the same path as a full run:

```text
Chapter 37 stopped the run. The request for https://novelfull.com/... failed: HTTP 503 (after 4 attempts).
Saved ~/Books/The Lantern Archivist.epub (36 of 120 chapters, 215.9 kB)
To get the other 84 chapters, type the same command again.
```

Type the same command again to continue. The tool does not request a stored chapter a second time, and it gets the chapters that the site added since the last run. The last line comes only after a network failure or Ctrl-C. After a bot check, a login page or a robots.txt rule, try again later.

The library does not remember a selection with an end, such as `1-50`, that you typed at the `Chapters` question. Then the last line names it, so that the same command gets the same chapters:

```text
To get the other 14 chapters, type the same command again with -c 1-50.
```

When the tool cannot write the book, for example because the disk is full, it shows the reason after the stop text, and no `Saved` line. The stored chapters stay in the library, and the same command writes the book.

When nothing is new for the book that the library remembers (all chapters, or a selection with no end such as `100-`), the tool does not write the file again:

```text
The Lantern Archivist: no new chapters. The book did not change.
```

A part with an end, such as `1-50`, is written again by each command that asks for it, with a `Saved` line. The tool does not request its stored chapters again.

A chapter page that does not exist or has no text does not stop the download. At the end of the run, the tool names each such chapter. When the book has a stored chapter after it, the book has a short note in its place:

```text
Chapter 37 has no text on the site. The book has a note in its place.
```

A later run tries the chapter again. Five such chapters in a row stop the download, because the page layout of the site has probably changed. The tool does not request a chapter that the site shows as locked. The summary gives the count and the numbers of the locked chapters, and a later run gets them when the site frees them.

When the site adds a chapter before a stored chapter, or removes a chapter, the book keeps each stored chapter, and the tool tells you:

```text
The site added 1 chapter before chapter 40. The book has it in the correct place.
40 chapters are no longer on the site. The book keeps them.
```

Of the runs that use one [library folder](#the-library-folder), only one at a time sends requests to a host name. A second such run on the same host name stops with exit code 1:

```text
A second lightnovel-get run uses novelfull.com now. Wait until it ends, then type the same command again.
```

Two runs with two different library folders, such as two values of `LIGHTNOVEL_GET_HOME`, send requests to one host name at the same time.

For a page or a cover, the tool tries a timeout, a failed connection, HTTP 429, and HTTP 5xx three more times. Before each new try, it waits 1, 2, and then 4 seconds. An HTTP 429 or 503 answer can ask for a different wait in its `Retry-After` header. The tool reads that value as a whole number of seconds, or as one HTTP date in the form `Wed, 21 Oct 2015 07:28:00 GMT` when the `Date` header of the answer is one date in that form too. For each other value, the tool uses its own waits. When the site asks for a wait of more than 0 seconds, the tool waits that time and shows the wait:

```text
novelfull.com asks for a wait of 30 seconds.
```

A wait of more than 120 seconds stops the download.

Three kinds of answer that the tool cannot read get no second try: a body that does not match a `Content-Encoding` header of `gzip`, `x-gzip` or `deflate`, a `Content-Length` header with two different values, and an answer with a status from 101 to 199, such as `103 Early Hints`. For them, the message says `the site sent an answer that the tool cannot read`. After a status from 101 to 199, the tool does not use that connection again. The tool does not decode a different `Content-Encoding` value, such as `br` or `zstd`. It reads the bytes as they came.

The interval is for each host name. The tool reads one robots.txt file for each scheme, host name and port, before the first request to them. Thus `http://novelfull.com` and `https://novelfull.com` have two robots.txt files and one interval. The default port of a scheme (80 for `http`, 443 for `https`) is the same as no port. When two robots.txt files of one host name give two `Crawl-delay` values, the tool uses the longer one. A host name with a dot at its end is the same host name. Thus `novelfull.com.` and `novelfull.com` have one interval and, for each scheme and port, one robots.txt file.

The tool reads a robots.txt file as UTF-8, also when the answer names a different charset. A byte order mark at the start of the file is not a part of the text. A `Crawl-delay` of more than 120 seconds stops the download before the first request for a page of that scheme, host name and port. A robots.txt file that the tool cannot use, such as a file whose `Crawl-delay` line under `User-agent: *` has 5000 digits, also stops the download.

The tool follows a redirect as a new request. For a new scheme, host name or port, it reads the robots.txt file first. Then it obeys the rules of that file and waits the interval. It follows 5 redirects for one address at most. The tool does not follow a redirect to an address that does not start with `http://` or `https://`, or to an address that has a user name or a password. It sends no request to that address, and the stop message names the redirect.

The tool checks each address in the form that it sends. In that form, `%2e` is a dot, the path has no `.` or `..` parts, and the address has no `#` part. Also, the host name is in small letters, a space is `%20`, and an empty `;` or `?` at the end is not sent. Thus the robots.txt rules for `/secret` apply to `/a/%2e%2e/secret`, and a rule that ends with `$` applies to an address with a `#` part.

A login address is an address whose path has a part that starts with `login` or `auth`, in capital or small letters. Examples are `/login.php`, `/auth/` and `/oauth/authorize`. A part that starts with `author` or `authors` and continues with no letter, such as `/author/` or `/authors-note`, is not a login part. A redirect is not to a login address when the requested path also has each of its login parts. The tool does not follow a redirect to a login address, and it sends no request to the target of such a redirect. An address that you type, or that a page gives, gets a request also when its path has a login part. The tool does not know other login pages, such as `/signin` or `/wp-login.php`.

The tool sends no user name and no password to a site. It does not read a netrc file, also when the `NETRC` variable names one. It uses the proxy settings of the environment, such as `HTTPS_PROXY`. A user name and a password in a proxy setting go to that proxy only.

The tool stops at once, with no second try, when it finds one of these. The cover has exceptions, which come after the table.

| The tool finds | The message |
|---|---|
| A bot check, by a `cf-mitigated` header with the value `challenge` or by a challenge page | `novelfull.com returned a bot check. This tool does not go around bot checks. Try again later.` |
| A redirect to a login address | `novelfull.com asks for a login. This tool does not log in.` |
| A robots.txt rule for the address | `The robots.txt file of novelfull.com does not permit this address. The tool stops.` |
| A robots.txt file that the site cannot send (HTTP 5xx or no connection) | `The robots.txt file of novelfull.com could not be read: HTTP 503. The tool stops.` |
| A robots.txt answer that the tool cannot read: a body that does not match a `Content-Encoding` header of `gzip`, `x-gzip` or `deflate`, two different `Content-Length` values, or a status from 101 to 199, such as `103 Early Hints` | `The robots.txt file of novelfull.com could not be read: the site sent an answer that the tool cannot read. The tool stops.` |
| A robots.txt file that the tool cannot use | `The robots.txt file of novelfull.com could not be read: the tool cannot use the content of the file. The tool stops.` |
| A `Crawl-delay` of more than 120 seconds | `The robots.txt file of novelfull.com asks for more than 120 seconds between two requests. The tool stops.` |

The tool asks for the cover before the chapters. For the cover, these do not stop the run. The tool shows a warning, writes the book with no cover, and sends no more requests for the cover:

- The robots.txt file of the cover host does not permit the cover address, or it gives one of the other robots.txt rows of the table.
- An address with a different scheme, host name or port from the novel address returns a bot check or a login page for the cover.

A bot check or a login page for the cover from the scheme, host name and port of the novel address stops the run, as for a chapter.

## The book file

The book path does not change when a download stops. All chapters give `<Title>.epub`. A part gives `<Title> (<chapters>).epub`, such as `The Lantern Archivist (1-50).epub`. The tool makes a long title shorter, so that the file name fits the file system.

Before the first chapter request, the tool examines the book path. An EPUB that the tool wrote for the same novel and the same chapters is replaced with no question. The tool does not replace it with a book that has fewer chapters with text. A note page in place of a chapter is not a chapter with text. In place of the `Saved` line, the tool then shows:

```text
~/Books/The Lantern Archivist.epub has 412 chapters and the new book has 20. The file was not replaced.
```

A file that the tool does not replace for this reason does not change the exit code.

For each other file at the path, the tool asks in a terminal, and the default is No:

```text
~/Books/The Lantern Archivist.epub exists and this tool did not write it for this novel. Replace it? [y/N]
```

When the input is not a terminal, the tool stops with exit code 2 and the text `Give a different path with -o.`

## The library folder

The library folder keeps the stored chapters, the cover, and the facts of each novel. The tool makes the folder at the first run.

| System | Library folder |
|---|---|
| macOS | `~/Library/Application Support/lightnovel-get` |
| Linux | `$XDG_DATA_HOME/lightnovel-get`, or `~/.local/share/lightnovel-get` when `XDG_DATA_HOME` is not set |
| Each system | The folder in the `LIGHTNOVEL_GET_HOME` variable, when it is set |

The folder has `library.sqlite3` and a `locks` folder. The library remembers the book path of the last run with `all` or with a selection that has no end, such as `100-`. The same command then needs no `--chapters`, and in a terminal the tool asks no question. When `-o` gives a new path, the tool writes the book there and tells you:

```text
The book is now at ~/Books/new/The Lantern Archivist.epub. The old file ~/Books/The Lantern Archivist.epub stays.
```

To remove one novel, use [`--forget`](#remove-a-novel-from-the-library). To remove the library, make sure that no `lightnovel-get` run is active, then remove the folder. On macOS:

```bash
rm -r ~/Library/Application\ Support/lightnovel-get
```

The EPUB files stay. The next run makes an empty library and downloads each chapter again.

## Exit codes

| Exit code | A novel name or address | `--update` | `--list` | `--forget` |
|---|---|---|---|---|
| 0 | The run reached its end, and no selected chapter failed. Locked chapters do not change this code. | The run reached its end, and no novel gave code 1. A novel with no remembered book, or a novel that a `--forget` command removed before its turn in the run, does not change this code. | The tool showed the table, or the sentence for an empty library. | The tool removed the novel. |
| 1 | The download stopped early, a selected chapter has no text on the site, or the book file was not written. | For one novel or more, the download stopped early, a selected chapter has no text on the site, the book file was not written, the tool did not write the file at the book path, the tool could not read the book path, or the tool sent no request because of an earlier stop on its host name. | The library cannot be used. | You answered No, the input ended before an answer, or the library cannot be used. |
| 2 | An argument is not valid, or the output file needs an answer and the input is not a terminal. | An argument is not valid. | An argument is not valid. | An argument is not valid, no novel has the text, more than one novel has it, or the input is not a terminal. |
| 130 | You pressed Ctrl-C. | You pressed Ctrl-C. | You pressed Ctrl-C. | You pressed Ctrl-C. |

## Read the EPUB

The book starts with a title page and a contents page, and then the chapters. The book has no cover page. A reader shows the cover image in its library view.

The tool accepts a JPEG, PNG, GIF or WebP cover image. It gets the image type from the image data, not from the address. If the cover download fails, or the file is not one of these images, the tool shows a warning and writes the book with no cover. The exception is a bot check or a login page from the scheme, host name and port of the novel address, which stops the run. See [If a download stops](#if-a-download-stops).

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
| `src/lightnovel_get/model.py` | The `Novel`, `ChapterRef`, `Listed`, `Paged`, `Cover`, `State`, and `ChapterSelection` types |
| `src/lightnovel_get/fetch.py` | The HTTP client with the delay, the retries, the lock for each host name, and the bot check error |
| `src/lightnovel_get/sources/` | One module for each site, and the `Source` and `Searchable` protocols |
| `src/lightnovel_get/toc.py` | The position of each chapter in a chapter list of pages |
| `src/lightnovel_get/store.py` | The library: the SQLite file with the novels, the chapters, and the cover |
| `src/lightnovel_get/run.py` | One run for a novel: the chapter list, the chapter downloads, the stop reasons, and the book write. Also `update_all`, which examines each novel of the library |
| `src/lightnovel_get/lookup.py` | `find`, which gives the novel for a typed text: a library novel, an address, a list of search results, or no result. Also the text rule for a novel name, the order of the search results by their title, and the shorter queries that `relaxed_queries` makes from the words of a name |
| `src/lightnovel_get/epub.py` | The book plan from the stored chapters, the book path, and the EPUB writer |
| `src/lightnovel_get/cli.py` | The arguments, the questions, the progress bar, and the texts on the screen |

To add a site, write a class in `src/lightnovel_get/sources/` that has the members of the `Source` protocol. For a search by name, the class also needs the `search` member of the `Searchable` protocol. Then add the class to `default_sources` in `src/lightnovel_get/sources/__init__.py`. `NovelfullSource` in `src/lightnovel_get/sources/novelfull.py` is the example.
