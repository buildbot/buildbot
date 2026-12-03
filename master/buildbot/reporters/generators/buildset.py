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

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import ClassVar

from twisted.internet import defer
from zope.interface import implementer

from buildbot import interfaces
from buildbot.process.results import statusToString
from buildbot.reporters import utils
from buildbot.reporters.message import MessageFormatter
from buildbot.reporters.message import MessageFormatterBase
from buildbot.reporters.utils import populate_report_build_prev_build
from buildbot.util.twisted import gather

from .utils import BuildStatusGeneratorMixin

if TYPE_CHECKING:
    from collections.abc import Sequence

    from buildbot.data.buildsets import BuildSetData
    from buildbot.master import BuildMaster
    from buildbot.reporters.base import ReporterBase
    from buildbot.reporters.message import ExtraInfo
    from buildbot.reporters.message import MessageBody
    from buildbot.reporters.utils import Report
    from buildbot.reporters.utils import ReportBuild
    from buildbot.util.twisted import InlineCallbacksType


@implementer(interfaces.IReportGenerator)
class BuildSetStatusGenerator(BuildStatusGeneratorMixin):
    wanted_event_keys = [
        ('buildsets', None, 'complete'),
    ]

    compare_attrs: ClassVar[Sequence[str]] = ['formatter']

    def __init__(
        self,
        mode: str | tuple[str, ...] = ("failing", "passing", "warnings"),
        tags: list[str] | None = None,
        builders: list[str] | None = None,
        schedulers: list[str] | None = None,
        branches: list[str] | None = None,
        add_logs: list[str] | bool | None = None,
        add_patch: bool = False,
        message_formatter: MessageFormatter | None = None,
    ) -> None:
        subject = "Buildbot %(result)s in %(title)s on %(builder)s"
        super().__init__(mode, tags, builders, schedulers, branches, subject, add_logs, add_patch)
        if message_formatter is not None:
            self.formatter = message_formatter
        else:
            self.formatter = MessageFormatter()

    @defer.inlineCallbacks
    def generate(
        self,
        master: BuildMaster,
        reporter: ReporterBase,
        key: tuple[str, ...],
        message: BuildSetData,
    ) -> InlineCallbacksType[Report | None]:
        bsid = message['bsid']
        res = yield utils.getDetailsForBuildset(
            master, bsid, want_properties=self._want_filter_properties()
        )
        buildset = res['buildset']

        builds = [build for build in res['builds'] if self.is_message_needed_by_props(build)]
        if self._want_previous_build():
            limiter = defer.DeferredSemaphore(utils.REPORT_DETAIL_FETCH_CONCURRENCY)
            yield gather(
                populate_report_build_prev_build(build, master, limiter) for build in builds
            )
        builds = [build for build in builds if self.is_message_needed_by_results(build)]
        if not builds:
            return None

        yield utils.getDetailsForBuilds(
            master,
            buildset,
            builds,
            want_properties=self.formatter.want_properties,
            want_steps=self.formatter.want_steps,
            want_logs=self.formatter.want_logs,
            add_logs=self.add_logs,
            want_logs_content=self.formatter.want_logs_content,
        )

        report = yield self.buildset_message(self.formatter, master, reporter, builds, buildset)
        return report

    @defer.inlineCallbacks
    def buildset_message(
        self,
        formatter: MessageFormatter,
        master: BuildMaster,
        reporter: ReporterBase,
        builds: list[ReportBuild],
        buildset: BuildSetData,
    ) -> InlineCallbacksType[Report]:
        # The given builds must refer to builds from a single buildset
        patches = []
        logs = []
        body: MessageBody = None
        subject = None
        msgtype = None
        extra_info: ExtraInfo | None = None
        users: set[str] = set()
        results = buildset["results"]
        for build in builds:
            patches.extend(self._get_patches_for_build(build))

            build_logs = yield self._get_logs_for_build(build)
            logs.extend(build_logs)

            blamelist = yield reporter.getResponsibleUsersForBuild(master, build['buildid'])
            users.update(set(blamelist))

            buildmsg = yield formatter.format_message_for_build(
                master, build, is_buildset=True, mode=self.mode, users=blamelist
            )

            msgtype, ok = self._merge_msgtype(msgtype, buildmsg['type'])
            if not ok:
                continue

            subject = self._merge_subject(subject, buildmsg['subject'])

            body, ok = self._merge_body(body, buildmsg['body'])
            if not ok:
                continue

            extra_info, ok = self._merge_extra_info(extra_info, buildmsg["extra_info"])
            if not ok:
                continue

        if subject is None and self.subject is not None:
            subject = self.subject % {
                'result': statusToString(results),
                'projectName': master.config.title,
                'title': master.config.title,
                'builder': 'whole buildset',
            }

        return {
            'body': body,
            'subject': subject,
            'type': msgtype,
            'results': results,
            'builds': builds,
            "buildset": buildset,
            'users': list(users),
            'patches': patches,
            'logs': logs,
            "extra_info": extra_info,
        }


@implementer(interfaces.IReportGenerator)
class BuildSetCombinedStatusGenerator:
    wanted_event_keys = [
        ("buildsets", None, "complete"),
    ]

    compare_attrs: ClassVar[Sequence[str]] = ["formatter"]

    def __init__(self, message_formatter: MessageFormatterBase) -> None:
        self.formatter = message_formatter

    @defer.inlineCallbacks
    def generate(
        self,
        master: BuildMaster,
        reporter: ReporterBase,
        key: tuple[str, ...],
        message: BuildSetData,
    ) -> InlineCallbacksType[Report | None]:
        bsid = message["bsid"]

        res = yield utils.getDetailsForBuildset(
            master,
            bsid,
            want_properties=self.formatter.want_properties,
            want_steps=self.formatter.want_steps,
            want_logs=self.formatter.want_logs,
            want_logs_content=self.formatter.want_logs_content,
        )

        builds = res['builds']
        buildset = res['buildset']

        report = yield self.buildset_message(self.formatter, master, reporter, buildset, builds)

        return report

    def check(self) -> None:
        pass

    def generate_name(self) -> str:
        return self.__class__.__name__

    @defer.inlineCallbacks
    def buildset_message(
        self,
        formatter: MessageFormatterBase,
        master: BuildMaster,
        reporter: ReporterBase,
        buildset: BuildSetData,
        builds: list[ReportBuild],
    ) -> InlineCallbacksType[Report]:
        buildmsg = yield formatter.format_message_for_buildset(
            master, buildset, builds, is_buildset=True, mode=("passing",), users=[]
        )

        return {
            "body": buildmsg["body"],
            "subject": buildmsg["subject"],
            "type": buildmsg["type"],
            "extra_info": buildmsg["extra_info"],
            "results": buildset["results"],
            "builds": builds,
            "buildset": buildset,
            "users": [],
            "patches": [],
            "logs": [],
        }
