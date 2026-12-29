# This file is part of Buildbot.  Buildbot is free software: you can
# redistribute it and/or modify it under the terms of the GNU General Public
# License as published by the Free Software Foundation, version 2.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE.  See the GNU General Public License for more
# details.
#
# You should have received a copy of the GNU General Public License along with
# this program; if not, write to the Free Software Foundation, Inc., 51
# Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# Copyright Buildbot Team Members

from packaging.version import Version
from twisted.internet import reactor
from twisted.internet.threads import blockingCallFromThread
from twisted.web.wsgi import WSGIResource

import buildbot
from buildbot.util import unicode2bytes
from buildbot.www.plugin import Application
from buildbot_wsgi_dashboards._version import version

_master_version = Version(buildbot.version)
_plugin_version = Version(version)
# a master newer than the plugin may have changed the APIs the plugin uses
if Version(_master_version.base_version) > Version(_plugin_version.base_version):
    raise RuntimeError(
        f"buildbot-wsgi-dashboards {version} does not support the newer buildbot {buildbot.version}: "
        f"upgrade buildbot-wsgi-dashboards to {_master_version.base_version} or newer"
    )

__version__ = version


class WSGIDashboardsApplication(Application):
    def setConfiguration(self, config):
        super().setConfiguration(config)
        for dashboard in config:
            dashboard['app'].buildbot_api = self
            resource = WSGIResource(reactor, reactor.getThreadPool(), dashboard['app'])
            self.resource.putChild(unicode2bytes(dashboard['name']), resource)

    def dataGet(self, path, **kwargs):
        if not isinstance(path, tuple):
            path = tuple(path.strip("/").split("/"))
        return blockingCallFromThread(reactor, self.master.data.get, path, **kwargs)


# create the interface for the setuptools entry point
ep = WSGIDashboardsApplication(__name__, "Buildbot WSGI Dashboard Glue")
