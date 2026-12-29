This is the directory for news fragments used by towncrier: https://github.com/hawkowl/towncrier

You create a news fragment in this directory when you make a change, and the file gets removed from this directory when the news is published.

towncrier has a few standard types of news fragments, signified by the file extension. These are:

.feature: Signifying a new feature.
.bugfix: Signifying a bug fix.
.doc: Signifying a documentation improvement.
.removal: Signifying a deprecation or removal of public API.
.change: Signifying a change of behavior
.misc: Miscellaneous change

The core of the filename can be the fixed issue number or any unique text relative to your work.
Buildbot project does not require a tracking ticket to be made for each contribution even if this is appreciated.

Write for Buildbot users: describe the effect of the change in one or two sentences, without the internal details.
CI checks the spelling of news fragments. If it rejects a correct word, add the word to master/docs/spelling_wordlist.txt.

Please point to the github bug using syntax: (:issue:`NNN`)
please point to classes, build steps and reporters using roles: :py:class:`~buildbot.process.build.Build`, :bb:step:`Git`, :bb:reporter:`HttpStatusPush`.
please use double backticks for other code, such as argument names and values: ``want_properties=False``.
