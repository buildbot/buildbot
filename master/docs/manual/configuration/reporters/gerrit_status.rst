.. bb:reporter:: GerritStatusPush

GerritStatusPush
++++++++++++++++

.. py:currentmodule:: buildbot.reporters.status_gerrit

:class:`GerritStatusPush` sends review of the :class:`Change` back to the Gerrit server, optionally also sending a message when a build is started.
GerritStatusPush can send a separate review for each build that completes, or a single review summarizing the results for all of the builds.

.. py:class:: GerritStatusPush(server, username, port=29418, identity_file=None, notify=None, generators=None)

   :param string server: Gerrit SSH server's address to use for push event notifications.
   :param string username: Gerrit SSH server's username.
   :param identity_file: (optional) Gerrit SSH identity file.
   :param int port: (optional) Gerrit SSH server's port (default: 29418)
   :param notify: (optional) Control who gets notified by Gerrit once the status is posted.
                  The possible values for `notify` can be found in your version of the
                  Gerrit documentation for the `gerrit review` command.
   :param list generators: (optional) A list of report generators that will be used to generate
                  the reviews to send to Gerrit. See :ref:`Report-Generators` for the list of
                  available generators.

.. note::

   By default, a single summary review is sent for each buildset once all of its builds have completed.

The ``body`` of the message produced by a generator is used as the review message.
Reports whose ``body`` is ``None`` are not sent.

The labels of the review are taken from the ``labels`` key of the extra information of the message, e.g. ``{"labels": {"Verified": 1, "Code-Review": 0}}``.
Use the ``extra_info_cb`` argument of :ref:`MessageFormatter` or return ``extra_info`` from the function given to :ref:`MessageFormatterFunctionRaw` to set it.
If no labels are given, the ``Verified`` label is set from the results of the builds in the report: ``-1`` if any build failed, ``0`` if any build is still running and ``1`` if all builds succeeded.
Set the labels to an empty dictionary to send only the message.

For example, the following configuration posts a review when each build finishes and sets the ``Verified`` label from the build result:

.. code-block:: python

    def gerrit_review(master, ctx):
        verified = 1 if ctx['results'] == util.SUCCESS else -1
        return {
            'body': f"Build {ctx['buildername']}: {util.Results[ctx['results']]}\n{ctx['build_url']}",
            'extra_info': {'labels': {'Verified': verified}},
        }

    c['services'].append(reporters.GerritStatusPush(
        'gerrit.example.com', 'buildbot',
        generators=[
            reporters.BuildStatusGenerator(
                message_formatter=reporters.MessageFormatterFunctionRaw(gerrit_review)),
        ]))

.. seealso::

   :src:`master/docs/examples/git_gerrit.cfg` and :src:`master/docs/examples/repo_gerrit.cfg` in the Buildbot distribution provide a full example setup of Git+Gerrit or Repo+Gerrit of :bb:reporter:`GerritStatusPush`.
