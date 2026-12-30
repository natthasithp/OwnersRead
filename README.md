# OwnersRead

OwnersRead converts complete books and documents into notes, verifies each note against its source with a second model, and provides search in English and Thai.

Summaries omit details such as individual table values and the entities to which they refer. OwnersRead divides a document into parts and writes one note per part. A note contains the key statements, every figure of
the part, and the original text. All content is searchable.

## Features

- Input formats: PDF, EPUB, web pages and web books
- Deterministic verification of quotations and figures, and verification of the remaining content by a second model
- Hybrid search by keyword and meaning, with queries in English or Thai against both languages
- Resumable queue with a report of missing parts
- Compliance with `robots.txt`
- Command-line interface and Python API

## Install

```bash
pip install ownersread
```

Linux, Python 3.10 or newer. Supported formats are PDF, EPUB, web pages and web books. Further requirements:

- [Meilisearch](https://www.meilisearch.com), one container is enough (tested with 1.60)
- three models with an OpenAI-style address: one that writes, another one that checks, and one that makes embeddings (bge-m3 knows both languages).
  Free models are sufficient.

## Quick start

```bash
ownersread setup                                   # writes settings.json: put your models in
export WRITER_KEY=... CHECKER_KEY=... MEILI_MASTER_KEY=...      # the names that stand in settings.json
ownersread add https://example.org/hen-book.pdf --topic poultry
ownersread run                                     # reads what is in the queue, for example every night
ownersread search "eggs in the first year"
ownersread open poultry/the-bluefoot-hen-p02.md
```

A search in Thai also searches in English, and the other way round:

```
$ ownersread search "ไก่บลูฟุตไข่ปีละกี่ฟอง"
{
 "question": "ไก่บลูฟุตไข่ปีละกี่ฟอง",
 "hits": [
  {
   "note": "poultry/the-bluefoot-hen-p02.md",
   "title": "The Bluefoot Hen",
   "source": "https://example.org/hen-book.pdf",
   "excerpt": "… 212 eggs in the first year …",
   "more_parts": ["poultry/the-bluefoot-hen-p01.md"]
  }
 ],
 "also_searched": "How many eggs does a Bluefoot hen lay in a year"
}
```

(The book is made up and the excerpt is shortened.)

From Python:

```python
from ownersread import OwnersRead

books = OwnersRead("settings.json")
books.search("eggs in the first year", k=5)["hits"]
books.open("poultry/the-bluefoot-hen-p02.md")["text"]
```

OwnersRead finds and opens notes. It does not generate answers. The calling agent should be instructed to answer only from the notes and to report when they do not contain the
answer.

## Command-line reference

| Command | What it does |
|---|---|
| `setup` | writes a first `settings.json` |
| `add WHERE...` | puts addresses or files in the queue. `--topic`, `--title`; `--again` reads a document once more. A page of one chapter brings the other chapters of its book along |
| `run` | reads what is in the queue. `--minutes N` starts no new part after that time |
| `status` | what is whole, what waits, what is missing and why |
| `search QUESTION` | `-k N` hits (5), `--topic` |
| `open NOTE` | prints a note, in pages: `--offset` |
| `hide NOTE...`, `show NOTE...` | takes notes out of the search and leaves the files; puts them back |
| `index` | brings the search to what the note files hold; `--force` does all of them again |

`-s FILE` before the command names another settings file, `-v` says more.

## Configuration

Keys never stand in the file, only the names of the variables that hold them.

| Key | What goes there |
|---|---|
| `library` | the folder for `notes/`, `sources/` (the queue) and `replaced/` (what a new reading took over) |
| `reader` | `name` and `about`: who the notes are for. With a name, a note gets a section on what the text is good for there |
| `languages` | `["English", "Thai"]`, or `["English"]` alone. Notes are written in English, with Thai search words on top |
| `models` | `writer`, `checker`, `translator`, `reranker`, `embedder`: each a list of steps, the next one is asked when one does not answer. A step may have a `timeout`, `gap_s` (seconds between two calls) and `retries` (when it is busy). `extra` goes into every call as it is. The embedder is one model, with its `dimensions`. No translator = one language; no reranker = the order of the search engine |
| `search` | `url`, `key_env` and `index` of your Meilisearch |
| `pdf_command` | a program that prints the text of a PDF, such as `["pdftotext", "-layout", "{file}", "-"]`. Without it, pypdf reads |
| `fallback_reader` | a service that reads a page this computer cannot, such as `https://r.jina.ai/`. **It sees the address** |
| `workers`, `parts_per_visit`, `max_parts` | parts written at the same time (1), parts of one document in one run (24), and where a document is cut (400) |

## How it works

- **Complete coverage.** A document is cut into parts of 6,500 characters, and all parts are on the list before the first one is written. The writer
  and the checker see the same whole part, and the end of the part before it.
- **Deterministic checks.** A quote stays in a note only when it stands in the source. Every sentence or table row with a figure the writer left out
  is added, word for word.
- **Verification by a second model**: invented facts, numbers assigned to the wrong group, inverted statements. A refused note is written once more with the
  reason. Without a verdict the note waits. After three runs without a good note, the part is reported as missing.
- **Resumable processing.** Drafts and the queue are on disk. When a document is read again, its old notes stay in the search until the first new one has
  passed, and are kept in a folder.
- **Hybrid search.** One hit for a document, its other parts named; a passage with your exact words first; the rest ordered by a
  model. When a model is busy the search still answers, in the plain order. When the search itself is down it raises an error and never says "nothing
  found".
- **Compliance with site rules**: `robots.txt`, also where it names AI bots, and pages that forbid use with AI. Only public addresses are opened.

## Limitations

- **Errors in the source are retained.** A note reproduces the content of its source.
- **The checker does not detect every error.** Detection is reliable for numbers and weak for inverted statements (see [Measurements](#measurements)). Every note therefore contains
  the original text.
- **No scanned pages, no pictures, no diagrams.** A PDF without text is refused. Tables come as well as your PDF reader brings them.
- **No other languages.** Sources in other languages may work; the search words, the translation and the tests are English and Thai.
- **It does not stop every order hidden in a web page.** Paragraphs with well-known phrases ("ignore the previous instructions") are taken out. A new
  wording gets through. `OwnersRead("settings.json", clean=my_filter)` puts your own filter in its place.
- **No rights are granted.** The user is responsible for the right to store notes and the text of a book. The notes contain the full text and must not be published.
- **Small libraries.** It is made for thousands of notes on one computer, not for millions.

## Measurements

Measured on 28 December 2026 on the library of the maintainer, in comparison with the system from which the package was extracted:

| What | Result |
|---|---|
| Same text through both: cutting into parts, reference lists, quotes, missing figures, titles, block pages, languages of a question (3,056 notes, 298 parts) | the same, every time |
| Cutting notes into pieces for the search | the same for 3,053 of 3,056 notes; in 3 a long line is cut one word apart |
| 6 documents fetched by both (web page, PDF, EPUB) | at least 99.9% of the words the same |
| 83 notes on two public farming books: figures of the source that are missing | 0 notes |
| The checker on 78 of these notes, without known errors | 78 passed |
| The checker on 12 planted errors | 6 of 6 wrong numbers found, **4 of 6 turned words** |
| 20 questions made from these books, both languages searched: the part with the answer among the first 5 hits | 14; among the hits and the other parts they name: 20 |

The search was measured without a reranker, on 1,419 pieces. How much a reranker improves the order was not measured. Writer: DeepSeek V4.1 Flash;
checker: a small Gemini model; embeddings: bge-m3; all free of charge. Free models reject calls under load: on the day of the test the writer rejected most
calls for about an hour. In this case the queue waits without loss of data, and processing takes longer.

43 questions on the same two books, 23 of them asked in earlier tests and 20 made from sentences of the second book, answered by a free DeepSeek model:

| | Right | Partly right | Wrong | Not answered |
|---|---|---|---|---|
| 43 questions | 42 | 1 | 0 | 0 |

The partly correct answer concerned the procedure of a risk analysis and covered mainly risk assessment, which is one part of it. An AI assistant graded every
answer against the text of the book or a prepared answer; no person and no second model graded them. The questions required about 364,000 tokens in total,
and 88 successful calls required 157 additional attempts because the model was overloaded.

The samples are small and originate from one library. Answer quality depends on the answering model, so results for other libraries must be measured separately.

## Production use

On the maintainer's production system, a nightly job processes a queue of books, articles and web pages, and AI agents answer from the resulting notes. The job uses the functions of the package (segmentation, prompts, quotation and
figure checks, EPUB and web page reading, `robots.txt`, search segments, second language) with its own queue and search. The `ownersread` command and the `OwnersRead` class combine the same functions for
stand-alone use; these two are not in production use there.

## Releases

Every version is first published as a release candidate, numbered `rc1` and upwards. pip installs a candidate only if the exact version or `--pre` is
specified. The candidate is deployed on the maintainer's production system. If no fault occurs, the same code is published as the final version; otherwise a
corrected candidate follows. This procedure has been in effect since 29 December 2026; 0.1.1 was released before it.

Changes per version are listed in the [CHANGELOG](https://github.com/natthasithp/OwnersRead/blob/main/CHANGELOG.md).

## The Owners packages

Each one installs and works on its own.

- [OwnersAsk](https://github.com/natthasithp/OwnersAsk): delegates a task to a lower-cost model and returns one size-capped, draft-only packet
- [OwnersEdit](https://github.com/natthasithp/OwnersEdit): selects which past edits the next AI draft may use, separated by recipient
- [OwnersFix](https://github.com/natthasithp/OwnersFix): checks a fix generated by an AI agent for weakened tests and protected paths before it is merged
- [OwnersMask](https://github.com/natthasithp/OwnersMask): replaces personal data in PostgreSQL and MariaDB dumps with consistent synthetic values
- [OwnersNumbers](https://github.com/natthasithp/OwnersNumbers): verifies that every figure in a text occurs in its sources
- [OwnersRead](https://github.com/natthasithp/OwnersRead): converts books and documents into source-checked, searchable notes
- [OwnersSecret](https://github.com/natthasithp/OwnersSecret): masks secret values in the tool output of an AI coding agent
- [OwnersTrace](https://github.com/natthasithp/OwnersTrace): counts the library functions that a test run executes
- [OwnersUpdate](https://github.com/natthasithp/OwnersUpdate): updates a Docker Compose service and restores version and data when a check fails
- [OwnersWord](https://github.com/natthasithp/OwnersWord): permits agent actions only on an order typed by the owner

MIT licensed.

## Development

```bash
pip install -e ".[test]"
pytest
```

The tests need no network and no model. All texts in the tests are synthetic, which contributions must preserve.
