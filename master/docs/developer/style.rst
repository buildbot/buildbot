Buildbot coding style
=====================

Documentation
-------------

Document the methods, behavior and usage of the classes that users might interact with.
Write this documentation in ``.rst`` files under ``master/docs/developer``, not in docstrings.
For private methods, or where code needs an explanation, use comments instead of a docstring.
Some docstrings remain in the code: move them to the documentation files when you modify that code.

In the ``.rst`` files, write each sentence on its own line.
This does not change the generated output, but it makes git diffs easier to read, because a change does not re-wrap the text around it.
Some files still use the old, wrapped style: we convert them as we update them.

Writing style
~~~~~~~~~~~~~

Follow the `Python documentation style guide <https://devguide.python.org/documentation/style-guide/>`_, with the additions and changes below.
These rules apply to new and modified text: you don't need to fix the rest of a page to change one part of it.

Words and sentences:

* Prefer the active voice, which says who or what does the action.
* Aim for short sentences (25 words or less).

Structure:

* Write a procedure as a numbered list, with one instruction in each step.
* Link classes, build steps and options with roles such as ``:py:class:``, ``:bb:step:`` or ``:option:``.

Comments
--------

Keep comments short, and write them for the next person who reads the code.
Explain why the code does something, when the code itself does not show it.
Context that explains why a change is made goes into the commit message.

Symbol names
------------

Buildbot follows :pep:`8` for the format of symbol names.
The public API is the documented API that external developers can rely on: see :ref:`Public-API`.
Any other method, function or attribute is private: start its name with an underscore.

In summary:

================================ ===================
Symbol type                      Format
================================ ===================
Methods and functions            under_scores
Method and function arguments    under_scores
Classes                          InitialCaps
Variables                        under_scores
Constants                        ALL_CAPS
Private symbols                  _leading_underscore
================================ ===================

For historical reasons, much of the existing public API uses interCaps names.
Keep these names for backwards compatibility, also when you override one of these methods.
Do not use interCaps for new names.

Many existing private names do not start with an underscore: you do not need to rename them.

Twisted idioms
--------------

A few well-defined patterns help to avoid surprises when you program with Twisted.

Prefer asynchronous methods
~~~~~~~~~~~~~~~~~~~~~~~~~~~

If a method does not block now, but could block in the future, make it a coroutine (``async def``) and document that it is asynchronous.
Almost anything might block, even getters and setters.

Older code returns a Deferred instead: see :ref:`Style-Coroutines` for how the two work together.

Helpful Twisted classes
~~~~~~~~~~~~~~~~~~~~~~~

Twisted has some useful, but little-known classes.
See the Twisted API documentation or source code for the full details.

:class:`twisted.internet.task.LoopingCall`
    Calls an asynchronous function repeatedly at set intervals.
    The loop stops if the function fails, so you usually need to wrap the function to capture and log errors.

:class:`twisted.application.internet.TimerService`
    Similar to ``LoopingCall``, but implemented as a service: the calls start and stop with the service.
    The calls also stop if the function fails.

Sequences of operations
~~~~~~~~~~~~~~~~~~~~~~~

Buildbot often needs to run a sequence of operations, many of which may block.
Other code can run between two of these operations, so take the same care as in a threaded application.

In new code, use coroutines (``async def``).
Existing code also uses ``inlineCallbacks`` and nested callbacks, described below to help you read it.
Prefer code that is easy to read and maintain over code that is fast.

.. _Style-Coroutines:

Coroutines
..........

Write new code as coroutines, with ``async def`` and ``await``.
They let you use the usual Python control structures.
For example, loops and nested loops stay easy to read:

.. code-block:: python

    async def my_method(self, x, y):
        xval = await get_something(x)

        for z in await get_z_values():
            y += z

        if xval > 10:
            return xval + y

        self.some_other_method()

A coroutine can ``await`` a Deferred directly.
However, Twisted and most of Buildbot expect a Deferred, not a coroutine, from the functions they call.
When they call your coroutine, for example as an overridden method, a callback or a service's ``startService``, convert it in one of these ways:

* Decorate the method with :py:func:`buildbot.util.twisted.async_to_deferred`, so that calling it returns a Deferred.
* Wrap a single call with ``defer.Deferred.fromCoroutine(coro())``.

Always import ``defer`` as a module, not the names within it.

inlineCallbacks
...............

Much of the existing code uses :class:`twisted.internet.defer.inlineCallbacks`, the older, generator-based form of coroutines, with ``yield`` instead of ``await``.
Do not use it in new code.

Nested callbacks
................

You can also see this older pattern in existing code, where each step is a nested function added to a Deferred:

.. code-block:: python

    def getRevInfo(revname):
        results = {}
        d = utils.getProcessOutput(git, ['rev-parse', revname])

        def parse_rev_parse(res):
            results['rev'] = res.strip()
            return utils.getProcessOutput(git, ['log', '-1', '--format=%s%n%b', results['rev']])

        d.addCallback(parse_rev_parse)

        @d.addCallback
        def parse_log(res):
            results['comments'] = res.strip()
            return results

        return d

Each callback receives the result of the previous one.
``@d.addCallback`` is a shortcut, not a real decorator: here, the value of ``parse_log`` is the Deferred, not the function.

Do not use this pattern in new code.
The same function is easier to read as a coroutine:

.. code-block:: python

    async def get_rev_info(revname):
        rev = (await utils.getProcessOutput(git, ['rev-parse', revname])).strip()
        comments = await utils.getProcessOutput(git, ['log', '-1', '--format=%s%n%b', rev])
        return {'rev': rev, 'comments': comments.strip()}

Locking
.......

Asynchronous code can still have concurrency problems.
Each time a sequence of operations waits for a Deferred, any other action can take place.

Try to perform actions atomically.
In the rare cases that need synchronization, use one of these:

* :py:class:`twisted.internet.defer.DeferredLock`
* :py:func:`buildbot.util.misc.deferredLocked`

Joining sequences
~~~~~~~~~~~~~~~~~

To run several operations in parallel and collect their results at the end, use :py:func:`twisted.internet.defer.gatherResults`:

.. code-block:: python

    async def get_rev_info(revname):
        rev, log = await defer.gatherResults(
            [
                utils.getProcessOutput(git, ['rev-parse', revname]),
                utils.getProcessOutput(git, ['log', '-1', '--format=%s%n%b', revname]),
            ],
            consumeErrors=True,
        )
        return dict(rev=rev.strip(), log=log.strip())

Here, ``gatherResults`` waits for both commands to finish and returns their results in order.
If one of them fails, it fails at once with a :py:class:`twisted.internet.defer.FirstError` that wraps the failure.
To get the outcome of every operation, including the failed ones, use :py:class:`twisted.internet.defer.DeferredList` instead.

Logging
~~~~~~~

In new code, log through the :py:mod:`twisted.logger` API, with one logger per module.
Do not use the legacy ``twisted.python.log.msg`` and ``log.err``.

.. code-block:: python

    from twisted.logger import Logger

    log = Logger()

    def process(self, name):
        log.info("processing {name}", name=name)
        try:
            ...
        except Exception:
            log.failure("failed to process {name}", name=name)

Pass values as keyword arguments that the format string refers to, and do not format the message yourself with an f-string or ``%``.
Twisted then renders the message only when needed, and log observers can still read the values.

Inside an ``except`` block, use ``log.failure`` to log the current exception with its traceback.

Functions that run outside of the main thread
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Reactors and Deferreds can only be used in the main thread.
To make it clear which functions run in another thread, start their names with ``thd_``, for example ``thd_hvac_get``.
For private functions, use ``_thd_``, for example ``_thd_start_instance``.
