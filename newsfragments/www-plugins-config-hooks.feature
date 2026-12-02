Web UI plugins can now handle their own ``c['www']`` keys by overriding the new ``check_config``, ``reconfig`` and ``get_frontend_config`` hooks of ``buildbot.www.plugin.Application``.
They (respectively) validate the configuration at load time, apply it at startup and on each reconfig, and add entries to the configuration served to the frontend.
