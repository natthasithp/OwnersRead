# OwnersRead

Reads whole books and documents into notes, has a second AI model check each note against the source, and finds the answers in English or Thai.

A summary loses what you need later: the number in the third table, the breed it belongs to. OwnersRead cuts a document into parts and writes one
note for each. A note has the ideas on top, every figure of the part under them, and the original text at the end. All of it can be searched.

Our own system reads this way every night. A job works through a queue of books, articles and web pages, and our AI agents answer from the notes.
We run the package's functions (cutting, prompts, quote and figure checks, EPUB and web page reading, `robots.txt`, search pieces, the second
language) inside our own job, with our own queue and search. The `ownersread` command and the `OwnersRead` class put the same functions together for
a computer that has none of that. We do not run those two ourselves.

## Install

```bash
pip install ownersread
```

Linux, Python 3.10 or newer. It reads PDF, EPUB, web pages and web books. You also need:

- [Meilisearch](https://www.meilisearch.com), one container is enough (tested with 1.60)
- three models with an OpenAI-style address: one that writes, another one that checks, and one that makes embeddings (bge-m3 knows both languages).
  Free ones will do; ours are free.

## Example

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

OwnersRead finds and opens notes. It does not write the answer. Tell your agent to answer only from the notes, and to say so when they do not hold the
answer.

## Commands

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

## Settings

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

- **It reads to the end.** A document is cut into parts of 6,500 characters, and all parts are on the list before the first one is written. The writer
  and the checker see the same whole part, and the end of the part before it.
- **Code checks what code can.** A quote stays in a note only when it stands in the source. Every sentence or table row with a figure the writer left out
  is added, word for word.
- **A second model checks the rest**: made-up facts, a number given to the wrong group, a word turned round. A refused note is written once more with the
  reason. Without a verdict the note waits. After three runs without a good note, the part is reported as missing.
- **A stop loses nothing.** Drafts and the queue are on disk. When a document is read again, its old notes stay in the search until the first new one has
  passed, and are kept in a folder.
- **It searches by words and by meaning.** One hit for a document, its other parts named; a passage with your exact words first; the rest ordered by a
  model. When a model is busy the search still answers, in the plain order. When the search itself is down it raises an error and never says "nothing
  found".
- **It keeps to the rules of the site**: `robots.txt`, also where it names AI bots, and pages that forbid use with AI. Only public addresses are opened.

## Limits

- **It does not make a wrong book right.** A note says what the source says.
- **The checker misses things.** It is good at numbers and weak at turned words; see the numbers below. The original text stands in every note for that
  reason.
- **No scanned pages, no pictures, no diagrams.** A PDF without text is refused. Tables come as well as your PDF reader brings them.
- **No other languages.** Sources in other languages may work; the search words, the translation and the tests are English and Thai.
- **It does not stop every order hidden in a web page.** Paragraphs with well-known phrases ("ignore the previous instructions") are taken out. A new
  wording gets through. `OwnersRead("settings.json", clean=my_filter)` puts your own filter in its place.
- **It is no licence.** Whether you may keep notes and the text of a book is for you to know. The notes hold the full text: do not publish them.
- **Small libraries.** It is made for thousands of notes on one computer, not for millions.

## Measured

On 28 December 2026, against the system this package was made from, on our own library:

| What | Result |
|---|---|
| Same text through both: cutting into parts, reference lists, quotes, missing figures, titles, block pages, languages of a question (3,056 notes, 298 parts) | the same, every time |
| Cutting notes into pieces for the search | the same for 3,053 of 3,056 notes; in 3 a long line is cut one word apart |
| 6 documents fetched by both (web page, PDF, EPUB) | at least 99.9% of the words the same |
| 83 notes on two public farming books: figures of the source that are missing | 0 notes |
| The checker on 78 of these notes, none of them wrong as far as we know | 78 passed |
| The checker on 12 planted errors | 6 of 6 wrong numbers found, **4 of 6 turned words** |
| 20 questions made from these books, both languages searched: the part with the answer among the first 5 hits | 14; among the hits and the other parts they name: 20 |

The search was measured without a reranker, on 1,419 pieces. How much a reranker improves the order was not measured. DeepSeek V4.1 Flash wrote, a small
Gemini model checked, bge-m3 made the vectors, all free. Free models refuse calls when they are busy: on the day of the test the writer turned away most
of them for about an hour. The queue waits then and nothing is lost, but a book takes longer.

43 questions on the same two books, 23 of them asked in earlier tests and 20 made from sentences of the second book, answered by a free DeepSeek model:

| | Right | Partly right | Wrong | Not answered |
|---|---|---|---|---|
| 43 questions | 42 | 1 | 0 | 0 |

The partly right one was asked how a risk analysis is done and explained mainly risk assessment, which is one part of it. An AI assistant read every
answer next to the text of the book or the prepared answer; no person and no second model graded them. The questions took about 364,000 tokens together,
and 88 calls that worked needed 157 more tries because the model was busy.

These are small numbers from one library. Answers depend on your answering model, so measure on your own books.

## Releases

A new version is published as a trial first, with a number that ends in `rc1`. pip gives you a trial only when you ask for it, by that exact number or
with `--pre`. We run the trial on our own server. If nothing breaks, the same code is published as the real version. If something does, we fix it and
publish the next trial. We started this on 29 December 2026; 0.1.1 came out before that.

What changed in each version is in the [CHANGELOG](https://github.com/natthasithp/OwnersRead/blob/main/CHANGELOG.md).

## The Owners packages

Each one installs and works on its own.

- [OwnersAsk](https://github.com/natthasithp/OwnersAsk): hands a whole task to a cheaper model and returns one small packet
- [OwnersEdit](https://github.com/natthasithp/OwnersEdit): picks which past edits the next AI draft may see
- [OwnersFix](https://github.com/natthasithp/OwnersFix): checks a fix an AI made by itself before it goes in
- [OwnersMask](https://github.com/natthasithp/OwnersMask): turns a database dump into a copy with made-up people in it
- [OwnersNumbers](https://github.com/natthasithp/OwnersNumbers): checks that every figure in a text stands in its sources
- [OwnersRead](https://github.com/natthasithp/OwnersRead): turns books and documents into checked, searchable notes
- [OwnersSecret](https://github.com/natthasithp/OwnersSecret): hides secret values in what an AI coding agent reads back
- [OwnersTrace](https://github.com/natthasithp/OwnersTrace): counts the library functions your tests really call
- [OwnersUpdate](https://github.com/natthasithp/OwnersUpdate): updates a Docker Compose service, and rolls it back with its data when the check fails
- [OwnersWord](https://github.com/natthasithp/OwnersWord): lets an AI agent act only on an order the owner typed

MIT licensed.

## Development

```bash
pip install -e ".[test]"
pytest
```

The tests need no network and no model. Every text in them is made up; please keep it so.
