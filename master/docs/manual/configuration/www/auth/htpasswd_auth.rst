.. _WWW-Auth-HTPasswdAuth:

HTPasswdAuth
============

.. py:class:: buildbot.www.auth.HTPasswdAuth(passwdFile)

    :param passwdFile: An :file:`.htpasswd` file to read

    This class implements simple username/password authentication against a standard :file:`.htpasswd` file.

    Install the ``htpasswd`` extra to verify standard hash formats, including bcrypt
    (``htpasswd -B``) and Apache MD5 (``$apr1$``)::

        pip install 'buildbot[htpasswd]'

    With that extra installed, authentication uses HTTP Basic auth (Digest needs a
    plaintext secret and is incompatible with hashed entries).

    Without the extra, Buildbot falls back to the previous plaintext-oriented
    behaviour; that fallback is deprecated.

    .. code-block:: python

        from buildbot.plugins import util
        c['www'] = {
            # ...
            'auth': util.HTPasswdAuth("my_htpasswd"),
        }
