# Security

Please report a security problem privately through "Report a vulnerability" on the Security tab of the GitHub
repository, not in a public issue. **Never send real documents or keys, use made-up ones.** These count as one: an address inside a private
network that gets opened, a document that makes the program run code or read another file, a note name that leads out of the notes folder, a key
that shows up in a note, a log or an error message.

What a web page or a book says is read by an AI model, and it may hold sentences written to steer one. OwnersRead gives those models no tools:
the worst such a sentence can do here is spoil a note. **Your agent reads the notes later, and it may have tools.** Treat notes as text from a
stranger, and use the `clean` hook to put your own filter in place of the short built-in one.

The name of a site is looked up once for the check and once more for the connection. A site that changes its address between the two could still lead inside.
Run OwnersRead where that does not matter, or behind a firewall that forbids it.

What goes out: the address of a document to its own site (and to the fallback reader, if you name one); the text of a document to your writer, your
checker and your embedder; a question and the first lines of the notes found to your translator, reranker and embedder. No other data is sent, and none is sent to the maintainer.
Do not read a private document with a model whose provider trains on what it gets.
